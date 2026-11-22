
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const config = window.MANGO_CONFIG || {};
  const auth = window.MangoAuth;

  const MAX_IMAGES = 20;
  const MAX_BYTES = 5 * 1024 * 1024;
  const CONCURRENCY = 2;
  const POLL_INTERVAL_MS = 3500;
  const POLL_TIMEOUT_MS = 180000;

  const ALLOWED_TYPES = new Set([
    "image/jpeg",
    "image/png",
    "image/webp"
  ]);

  let authenticated = false;
  let batchRunning = false;
  let specimens = [];
  let historyRecords = [];
  let nextSpecimenId = 1;
  let previousFocus = null;

  const sleep = (ms) =>
    new Promise((resolve) => setTimeout(resolve, ms));

  function first(object, ...keys) {
    for (const key of keys) {
      if (object?.[key] !== undefined &&
          object?.[key] !== null) {
        return object[key];
      }
    }
    return null;
  }

  function unwrap(data) {
    return data?.prediction ||
           data?.item ||
           data?.data?.prediction ||
           data?.data?.item ||
           data?.data ||
           data;
  }

  function getStatus(record) {
    return String(
      first(record, "status") || ""
    ).toUpperCase();
  }

  function getLabel(record) {
    return first(
      record,
      "disease",
      "label",
      "predictedClass",
      "predictedDisease",
      "predictionLabel",
      "className"
    );
  }

  function getConfidence(record) {
    return first(
      record,
      "confidence",
      "score",
      "probability"
    );
  }

  function normalizedScore(value) {
    if (value === null ||
        value === undefined ||
        value === "") {
      return null;
    }

    let number = Number(value);

    if (!Number.isFinite(number) || number < 0) {
      return null;
    }

    // Supports fractions, e.g. 0.92,
    // and percentage-valued responses, e.g. 92.
    if (number > 1 && number <= 100) {
      number /= 100;
    }

    return Math.min(number, 1);
  }

  function percent(value) {
    const score = normalizedScore(value);

    return score === null
      ? "—"
      : `${(score * 100).toFixed(1)}%`;
  }

  function formatBytes(bytes) {
    return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  }

  function showMessage(text, isError = false) {
    const box = $("app-message");
    box.hidden = !text;
    box.textContent = text || "";
    box.classList.toggle("error", isError);
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);

    if (className) {
      node.className = className;
    }

    if (text !== undefined) {
      node.textContent = String(text);
    }

    return node;
  }

  // --------------------------------------------------
  // Authentication
  // --------------------------------------------------

  function clearSpecimens() {
    for (const specimen of specimens) {
      URL.revokeObjectURL(specimen.previewUrl);
    }

    specimens = [];
    closeLightbox();
    renderGallery();
  }

  function setAuthenticated(value) {
    authenticated = Boolean(value);

    $("public-view").hidden = authenticated;
    $("workspace").hidden = !authenticated;
    $("private-nav").hidden = !authenticated;
    $("user-pill").hidden = !authenticated;

    $("auth-btn").textContent =
      authenticated ? "Sign out" : "Sign in";

    if (authenticated) {
      const user = auth.user?.() || {};
      const name = user.display || "Researcher";

      $("header-user").textContent = name;
      $("welcome-name").textContent = name;
    } else {
      historyRecords = [];
      clearSpecimens();

      $("stat-total").textContent = "—";
      $("stat-completed").textContent = "—";

      $("history-detail").hidden = true;
      showMessage("");
    }
  }

  async function login() {
    try {
      await auth.login();
    } catch (error) {
      showMessage(error.message, true);
      alert(error.message || "Could not start sign-in.");
    }
  }

  function logout() {
    if (batchRunning) {
      showMessage(
        "Please finish the current upload batch before signing out.",
        true
      );
      return;
    }

    setAuthenticated(false);
    auth.logout();
  }

  $("auth-btn").addEventListener("click", () => {
    authenticated ? logout() : login();
  });

  $("hero-sign-in").addEventListener("click", login);

  function showView(view) {
    if (!authenticated) {
      return;
    }

    const history = view === "history";

    $("analyze-view").hidden = history;
    $("history-view").hidden = !history;
    $("history-detail").hidden = true;

    document.querySelectorAll(".nav-link").forEach(
      (button) => {
        const active = button.dataset.view === view;

        button.classList.toggle("active", active);
        button.setAttribute(
          "aria-current",
          active ? "page" : "false"
        );
      }
    );

    if (history) {
      loadHistory(true);
    }
  }

  document.querySelectorAll(".nav-link").forEach(
    (button) => {
      button.addEventListener("click", () => {
        showView(button.dataset.view);
      });
    }
  );

  // --------------------------------------------------
  // Image selection and preview
  // --------------------------------------------------

  function addImages(files) {
    if (!authenticated || batchRunning) {
      return;
    }

    let accepted = 0;
    let invalid = 0;
    let duplicates = 0;

    for (const file of Array.from(files)) {
      if (specimens.length >= MAX_IMAGES) {
        break;
      }

      if (!ALLOWED_TYPES.has(file.type) ||
          file.size <= 0 ||
          file.size > MAX_BYTES) {
        invalid++;
        continue;
      }

      const duplicate = specimens.some(
        (item) =>
          item.file.name === file.name &&
          item.file.size === file.size &&
          item.file.lastModified === file.lastModified
      );

      if (duplicate) {
        duplicates++;
        continue;
      }

      specimens.push({
        localId: nextSpecimenId++,
        file,
        previewUrl: URL.createObjectURL(file),
        state: "ready",
        detail: "Ready to upload and analyze.",
        predictionId: null,
        result: null
      });

      accepted++;
    }

    $("file-input").value = "";

    renderGallery();

    if (accepted) {
      showMessage(
        `${accepted} image${accepted === 1 ? "" : "s"} added to your collection.`
      );
    } else if (invalid || duplicates) {
      showMessage(
        "No new valid images were added. Use JPG, PNG, or WEBP files under 5 MB.",
        true
      );
    }

    if (specimens.length === MAX_IMAGES) {
      showMessage(
        "The gallery has reached its 20-image limit."
      );
    }
  }

  const fileInput = $("file-input");
  const dropzone = $("dropzone");

  function openFilePicker() {
    if (authenticated && !batchRunning) {
      fileInput.click();
    }
  }

  dropzone.addEventListener("click", openFilePicker);

  $("browse-btn").addEventListener(
    "click",
    openFilePicker
  );

  dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" ||
        event.key === " ") {
      event.preventDefault();
      openFilePicker();
    }
  });

  fileInput.addEventListener("change", () => {
    addImages(fileInput.files);
  });

  dropzone.addEventListener("dragover", (event) => {
    event.preventDefault();

    if (!batchRunning) {
      dropzone.classList.add("dragging");
    }
  });

  dropzone.addEventListener("dragleave", () => {
    dropzone.classList.remove("dragging");
  });

  dropzone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragging");

    addImages(event.dataTransfer.files);
  });

  // Prevent the browser opening a dropped image as a new page.
  document.addEventListener("dragover", (event) => {
    event.preventDefault();
  });

  document.addEventListener("drop", (event) => {
    event.preventDefault();
  });

  function openLightbox(specimen) {
    previousFocus = document.activeElement;

    $("lightbox-image").src = specimen.previewUrl;
    $("lightbox-caption").textContent =
      specimen.file.name;

    $("lightbox").hidden = false;
    $("lightbox-close").focus();
    document.body.style.overflow = "hidden";
  }

  function closeLightbox() {
    $("lightbox").hidden = true;
    $("lightbox-image").removeAttribute("src");
    document.body.style.overflow = "";

    if (previousFocus?.isConnected) {
      previousFocus.focus();
    }

    previousFocus = null;
  }

  $("lightbox-close").addEventListener(
    "click",
    closeLightbox
  );

  $("lightbox").addEventListener("click", (event) => {
    if (event.target === $("lightbox")) {
      closeLightbox();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" &&
        !$("lightbox").hidden) {
      closeLightbox();
    }
    if (event.key === "Tab" &&
        !$("lightbox").hidden) {
      event.preventDefault();
      $("lightbox-close").focus();
    }
  });

  // --------------------------------------------------
  // Prediction scores
  // --------------------------------------------------

  function renderScores(container, record) {
    container.replaceChildren();

    const top = first(
      record,
      "top3",
      "topThree",
      "topPredictions"
    );

    const entries =
      Array.isArray(top) && top.length
        ? top.slice(0, 3)
        : [{
            disease: getLabel(record) || "Prediction",
            confidence: getConfidence(record)
          }];

    entries.forEach((entry, index) => {
      const name =
        typeof entry === "string"
          ? entry
          : first(
              entry,
              "disease",
              "label",
              "className",
              "class",
              "name"
            ) || "Unknown";

      const score =
        typeof entry === "string"
          ? null
          : getConfidence(entry);

      const item = element("div", "score-item");
      const heading = element("div", "score-heading");

      const nameNode = element(
        "span",
        "",
        `${index + 1}. ${name}`
      );

      const scoreNode = element(
        "strong",
        "",
        percent(score)
      );

      heading.append(nameNode, scoreNode);

      const track = element("div", "score-track");
      const fill = element("div", "score-fill");

      fill.style.width =
        `${(normalizedScore(score) ?? 0) * 100}%`;

      track.appendChild(fill);
      item.append(heading, track);
      container.appendChild(item);
    });
  }

  // --------------------------------------------------
  // Large gallery cards
  // --------------------------------------------------

  function uiStatus(state) {
    const labels = {
      ready: "Ready",
      requesting: "Preparing",
      uploading: "Uploading",
      queued: "Queued",
      processing: "Processing",
      retrying: "Retrying",
      completed: "Completed",
      failed: "Failed",
      later: "Pending"
    };

    return labels[state] || state;
  }

  function uiStatusClass(state) {
    if (state === "completed") {
      return "completed";
    }

    if (state === "failed") {
      return "failed";
    }

    if ([
      "requesting",
      "uploading",
      "queued",
      "processing",
      "retrying",
      "later"
    ].includes(state)) {
      return "running";
    }

    return "";
  }

  function makeSpecimenCard(specimen, index) {
    const card = element(
      "article",
      "specimen-card"
    );

    const imageButton = element(
      "button",
      "specimen-image-button"
    );

    imageButton.type = "button";
    imageButton.setAttribute(
      "aria-label",
      `View ${specimen.file.name} at full size`
    );

    const image = element("img", "specimen-image");
    image.src = specimen.previewUrl;
    image.alt = `Selected specimen: ${specimen.file.name}`;

    const hint = element(
      "span",
      "image-open-hint",
      "⤢ View larger"
    );

    imageButton.append(image, hint);
    imageButton.addEventListener("click", () => {
      openLightbox(specimen);
    });

    const content = element(
      "div",
      "specimen-content"
    );

    const top = element("div", "specimen-top");

    top.append(
      element(
        "span",
        "specimen-index",
        `SPECIMEN ${String(index + 1).padStart(2, "0")}`
      ),
      element(
        "span",
        `specimen-status ${uiStatusClass(specimen.state)}`,
        uiStatus(specimen.state)
      )
    );

    const name = element(
      "strong",
      "specimen-name",
      specimen.file.name
    );

    const meta = element(
      "div",
      "specimen-meta"
    );

    meta.append(
      element("span", "", formatBytes(specimen.file.size)),
      element("span", "", specimen.file.type.split("/")[1].toUpperCase())
    );

    const feedback = element(
      "div",
      specimen.state === "failed"
        ? "specimen-feedback error"
        : "specimen-feedback"
    );

    if (specimen.state === "completed" &&
        specimen.result) {

      feedback.append(
        element(
          "span",
          "",
          "TOP PREDICTED CATEGORY"
        ),
        element(
          "strong",
          "",
          getLabel(specimen.result) || "Unknown"
        ),
        element(
          "p",
          "",
          `Model score: ${percent(
            getConfidence(specimen.result)
          )}`
        )
      );

      const scores = element(
        "div",
        "score-list"
      );

      renderScores(scores, specimen.result);
      feedback.appendChild(scores);

    } else {
      feedback.append(
        element(
          "span",
          "",
          "ANALYSIS STATUS"
        ),
        element(
          "strong",
          "",
          uiStatus(specimen.state)
        ),
        element(
          "p",
          "",
          specimen.detail
        )
      );
    }

    content.append(top, name, meta, feedback);

    if (!batchRunning) {
      const remove = element(
        "button",
        "remove-image",
        "Remove from gallery"
      );

      remove.type = "button";

      remove.addEventListener("click", () => {
        URL.revokeObjectURL(specimen.previewUrl);

        specimens = specimens.filter(
          (item) => item !== specimen
        );

        renderGallery();
      });

      content.appendChild(remove);
    }

    card.append(imageButton, content);
    return card;
  }

  function renderGallery() {
    const container = $("image-gallery");
    container.replaceChildren();

    $("collection-section").hidden =
      specimens.length === 0;

    const readyCount = specimens.filter(
      (item) => item.state === "ready"
    ).length;

    const completedCount = specimens.filter(
      (item) => item.state === "completed"
    ).length;

    const pendingCount = specimens.filter(
      (item) => ![
        "ready",
        "completed",
        "failed"
      ].includes(item.state)
    ).length;

    $("selected-count").textContent =
      `${specimens.length} image${
        specimens.length === 1 ? "" : "s"
      }`;

    const analyzeButton = $("analyze-all-btn");

    analyzeButton.disabled =
      batchRunning || readyCount === 0;

    analyzeButton.textContent = batchRunning
      ? "Analyzing collection…"
      : `Analyze ${readyCount} image${
          readyCount === 1 ? "" : "s"
        }`;

    $("clear-btn").disabled = batchRunning;
    $("browse-btn").disabled = batchRunning;
    fileInput.disabled = batchRunning;

    $("batch-summary").textContent =
      `${completedCount} completed · ${
        pendingCount
      } pending or processing`;

    specimens.forEach((specimen, index) => {
      container.appendChild(
        makeSpecimenCard(specimen, index)
      );
    });
  }

  function setSpecimenState(
    specimen,
    state,
    detail = ""
  ) {
    specimen.state = state;
    specimen.detail = detail;
    renderGallery();
  }

  $("clear-btn").addEventListener("click", () => {
    if (!batchRunning) {
      clearSpecimens();
      showMessage("");
    }
  });

  // --------------------------------------------------
  // Authenticated API
  // --------------------------------------------------

  async function api(path, options = {}) {
    const token = await auth.accessToken();

    if (!token) {
      throw new Error(
        "Your session has expired. Please sign in again."
      );
    }

    const base = String(
      config.apiBaseUrl || ""
    ).replace(/\/$/, "");

    if (!base) {
      throw new Error("API URL is not configured.");
    }

    const headers = {
      Authorization: `Bearer ${token}`,
      ...options.headers
    };

    if (options.body) {
      headers["Content-Type"] = "application/json";
    }

    const response = await fetch(base + path, {
      ...options,
      headers,
      cache: "no-store"
    });

    const data = await response.json()
      .catch(() => ({}));

    if (!response.ok) {
      const reason =
        typeof data.error === "string"
          ? data.error
          : data.message ||
            `API request failed: ${response.status}`;

      throw new Error(reason);
    }

    return data;
  }

  // --------------------------------------------------
  // S3 POST and inference
  // --------------------------------------------------

  async function createAndUpload(specimen) {
    const file = specimen.file;

    setSpecimenState(
      specimen,
      "requesting",
      "Requesting a secure upload URL."
    );

    // IMPORTANT: The backend expects sizeBytes, not size.
    const created = await api("/predictions", {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        contentType: file.type,
        sizeBytes: file.size
      })
    });

    const data = created.data || created;

    const upload =
      data.upload ||
      data.presignedPost ||
      data.presigned_post;

    const predictionId =
      data.predictionId ||
      data.id;

    if (!upload?.url ||
        !upload?.fields ||
        !predictionId) {
      throw new Error(
        "Invalid upload response from the API."
      );
    }

    specimen.predictionId = predictionId;

    const form = new FormData();

    Object.entries(upload.fields).forEach(
      ([key, value]) => {
        form.append(key, value);
      }
    );

    form.append("file", file);

    setSpecimenState(
      specimen,
      "uploading",
      "Uploading the specimen to S3."
    );

    const response = await fetch(upload.url, {
      method: "POST",
      body: form
    });

    if (!response.ok) {
      throw new Error(
        `S3 upload failed: HTTP ${response.status}`
      );
    }

    setSpecimenState(
      specimen,
      "queued",
      "Image received. Waiting for inference."
    );

    return predictionId;
  }

  async function pollPrediction(
    specimen,
    predictionId
  ) {
    const deadline = Date.now() + POLL_TIMEOUT_MS;

    while (Date.now() < deadline) {
      await sleep(POLL_INTERVAL_MS);

      const response = await api(
        `/predictions/${encodeURIComponent(predictionId)}`
      );

      const result = unwrap(response);
      const status = getStatus(result);

      if (status === "COMPLETED") {
        specimen.result = result;

        setSpecimenState(
          specimen,
          "completed",
          "Analysis completed successfully."
        );

        return;
      }

      if (status === "FAILED") {
        setSpecimenState(
          specimen,
          "failed",
          String(
            first(
              result,
              "errorMessage",
              "errorCode"
            ) || "The analysis failed."
          )
        );

        return;
      }

      if (status === "PROCESSING") {
        setSpecimenState(
          specimen,
          "processing",
          "The model is analyzing your leaf."
        );
      } else if (status === "RETRYING") {
        setSpecimenState(
          specimen,
          "retrying",
          "The analysis is being retried."
        );
      } else {
        setSpecimenState(
          specimen,
          "queued",
          "Waiting for an inference worker."
        );
      }
    }

    setSpecimenState(
      specimen,
      "later",
      "Still pending. View History later to check the result."
    );
  }

  async function analyzeSpecimen(specimen) {
    try {
      const predictionId =
        await createAndUpload(specimen);

      await pollPrediction(
        specimen,
        predictionId
      );

    } catch (error) {
      // An API/network error does not necessarily mean that
      // the server-side prediction has failed.
      setSpecimenState(
        specimen,
        "later",
        `${error.message || "Request interrupted."} ${
          specimen.predictionId
            ? "Check History before uploading again."
            : "No upload was confirmed."
        }`
      );
    }
  }

  async function analyzeBatch() {
    if (batchRunning || !authenticated) {
      return;
    }

    const ready = specimens.filter(
      (specimen) => specimen.state === "ready"
    );

    if (!ready.length) {
      return;
    }

    batchRunning = true;
    $("auth-btn").disabled = true;
    renderGallery();

    showMessage(
      `Analyzing ${ready.length} specimen${
        ready.length === 1 ? "" : "s"
      }.`
    );

    let next = 0;

    async function worker() {
      while (next < ready.length) {
        const specimen = ready[next++];
        await analyzeSpecimen(specimen);
      }
    }

    try {
      await Promise.all(
        Array.from(
          { length: Math.min(CONCURRENCY, ready.length) },
          () => worker()
        )
      );

      await loadHistory(true);

      const completed = ready.filter(
        (item) => item.state === "completed"
      ).length;

      showMessage(
        `${completed}/${ready.length} analyses completed. ${
          completed < ready.length
            ? "Review individual cards and History for remaining results."
            : "All results are ready."
        }`
      );

    } finally {
      batchRunning = false;
      $("auth-btn").disabled = false;
      renderGallery();
    }
  }

  $("analyze-all-btn").addEventListener(
    "click",
    analyzeBatch
  );

  // --------------------------------------------------
  // History
  // --------------------------------------------------

  function formatDate(value) {
    const date = new Date(value || "");

    if (Number.isNaN(date.getTime())) {
      return "—";
    }

    return date.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit"
    });
  }

  function historyCell(value) {
    return element("td", "", value ?? "—");
  }

  function renderHistory() {
    const body = $("history-body");
    body.replaceChildren();

    const search = $("history-search")
      .value.trim().toLowerCase();

    const filter = $("history-filter").value;

    const filtered = historyRecords.filter(
      (record) => {
        const status = getStatus(record);

        const matchesStatus =
          filter === "all" ||
          status === filter ||
          (filter === "pending" &&
           status !== "COMPLETED" &&
           status !== "FAILED");

        const content = [
          record.predictionId,
          record.id,
          getLabel(record),
          status
        ].join(" ").toLowerCase();

        return matchesStatus &&
               content.includes(search);
      }
    );

    $("history-count").textContent =
      `${filtered.length} records`;

    if (!filtered.length) {
      const row = element("tr");
      const cell = element(
        "td",
        "table-empty",
        "No matching prediction records."
      );

      cell.colSpan = 6;
      row.appendChild(cell);
      body.appendChild(row);
      return;
    }

    for (const record of filtered) {
      const row = element("tr");

      const id = String(
        record.predictionId || record.id || ""
      );

      row.append(
        historyCell(id ? `${id.slice(0, 8)}…` : "—"),
        historyCell(getLabel(record) || "—"),
        historyCell(percent(getConfidence(record)))
      );

      const statusCell = element("td");

      const status = getStatus(record);

      const chip = element(
        "span",
        `status-chip ${
          status === "COMPLETED"
            ? "completed"
            : status === "FAILED"
            ? "failed"
            : ""
        }`,
        status || "UNKNOWN"
      );

      statusCell.appendChild(chip);
      row.appendChild(statusCell);

      row.appendChild(
        historyCell(
          formatDate(
            record.createdAt || record.updatedAt
          )
        )
      );

      const actionCell = element("td");

      if (id) {
        const button = element(
          "button",
          "record-view",
          "View ↗"
        );

        button.type = "button";

        button.addEventListener("click", () => {
          openHistoryDetail(id);
        });

        actionCell.appendChild(button);
      }

      row.appendChild(actionCell);
      body.appendChild(row);
    }
  }

  async function loadHistory(quiet = false) {
    if (!authenticated) {
      return;
    }

    try {
      const response = await api("/predictions");

      const records = Array.isArray(response)
        ? response
        : response.items ||
          response.predictions ||
          response.data?.items ||
          response.data?.predictions ||
          [];

      if (!Array.isArray(records)) {
        throw new Error(
          "Unexpected response from prediction history."
        );
      }

      historyRecords = [...records].sort(
        (a, b) =>
          String(b.createdAt || "")
            .localeCompare(String(a.createdAt || ""))
      );

      $("stat-total").textContent =
        historyRecords.length;

      $("stat-completed").textContent =
        historyRecords.filter(
          (record) =>
            getStatus(record) === "COMPLETED"
        ).length;

      renderHistory();

      if (!quiet) {
        showMessage("History refreshed.");
      }

    } catch (error) {
      showMessage(
        `Unable to load history: ${error.message}`,
        true
      );
    }
  }

  async function openHistoryDetail(predictionId) {
    const detail = $("history-detail");
    detail.hidden = false;

    $("detail-name").textContent =
      "Loading prediction…";

    $("detail-status").textContent = "";
    $("detail-confidence").textContent = "";
    $("detail-scores").replaceChildren();

    try {
      const response = await api(
        `/predictions/${encodeURIComponent(predictionId)}`
      );

      const record = unwrap(response);

      $("detail-name").textContent =
        getLabel(record) || "Prediction record";

      $("detail-status").textContent =
        `Status: ${getStatus(record)}`;

      $("detail-confidence").textContent =
        percent(getConfidence(record));

      if (getStatus(record) === "COMPLETED") {
        renderScores(
          $("detail-scores"),
          record
        );
      }

    } catch (error) {
      $("detail-name").textContent =
        "Unable to load prediction";

      $("detail-status").textContent =
        error.message;
    }

    detail.scrollIntoView({
      behavior: "smooth",
      block: "nearest"
    });
  }

  $("detail-close").addEventListener(
    "click",
    () => {
      $("history-detail").hidden = true;
    }
  );

  $("refresh-btn").addEventListener(
    "click",
    () => loadHistory()
  );

  $("history-search").addEventListener(
    "input",
    renderHistory
  );

  $("history-filter").addEventListener(
    "change",
    renderHistory
  );

  // --------------------------------------------------
  // Start application
  // --------------------------------------------------

  async function initialize() {
    setAuthenticated(false);

    if (!auth?.signedIn?.()) {
      return;
    }

    try {
      const token = await auth.accessToken();

      if (!token) {
        return;
      }

      setAuthenticated(true);
      showView("analyze");

      await loadHistory(true);

    } catch (error) {
      setAuthenticated(false);
      console.error(
        "Authentication initialization failed:",
        error
      );
    }
  }

  renderGallery();
  initialize();
})();
