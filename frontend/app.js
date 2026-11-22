
import { config } from "./config.js";

const CALLBACK_URL = "http://localhost:8000/callback";

const STORAGE = {
  state: "mango.oauth.state",
  verifier: "mango.oauth.verifier",
  accessToken: "mango.auth.accessToken",
  expiresAt: "mango.auth.expiresAt",
};

const MAX_IMAGE_BYTES = 8 * 1024 * 1024;

const ALLOWED_TYPES = new Set([
  "image/jpeg",
  "image/png",
  "image/webp",
]);

function randomUrlSafeString(length = 32) {
  const bytes = crypto.getRandomValues(
    new Uint8Array(length),
  );

  return btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

async function createCodeChallenge(verifier) {
  const bytes = new TextEncoder().encode(verifier);
  const digest = await crypto.subtle.digest(
    "SHA-256",
    bytes,
  );

  return btoa(
    String.fromCharCode(...new Uint8Array(digest)),
  )
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

async function startAuthentication(signUp = false) {
  const verifier = randomUrlSafeString(64);
  const state = randomUrlSafeString(32);
  const challenge = await createCodeChallenge(verifier);

  sessionStorage.setItem(STORAGE.verifier, verifier);
  sessionStorage.setItem(STORAGE.state, state);

  const path = signUp
    ? "/signup"
    : "/oauth2/authorize";

  const url = new URL(path, config.cognitoDomain);

  url.search = new URLSearchParams({
    response_type: "code",
    client_id: config.clientId,
    redirect_uri: CALLBACK_URL,
    scope: "openid email profile",
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
  }).toString();

  window.location.assign(url.toString());
}

async function completeAuthentication() {
  const params = new URLSearchParams(
    window.location.search,
  );

  if (params.has("error")) {
    throw new Error(
      params.get("error_description") ||
      params.get("error"),
    );
  }

  const code = params.get("code");
  const state = params.get("state");

  const expectedState = sessionStorage.getItem(
    STORAGE.state,
  );

  const verifier = sessionStorage.getItem(
    STORAGE.verifier,
  );

  if (!code || !state || !expectedState || !verifier) {
    throw new Error("Missing authentication parameters");
  }

  if (state !== expectedState) {
    throw new Error("OAuth state verification failed");
  }

  const body = new URLSearchParams({
    grant_type: "authorization_code",
    client_id: config.clientId,
    code,
    redirect_uri: CALLBACK_URL,
    code_verifier: verifier,
  });

  const response = await fetch(
    `${config.cognitoDomain}/oauth2/token`,
    {
      method: "POST",
      headers: {
        "Content-Type":
          "application/x-www-form-urlencoded",
      },
      body,
    },
  );

  const tokens = await response.json();

  if (!response.ok || !tokens.access_token) {
    throw new Error(
      tokens.error_description ||
      tokens.error ||
      "Token exchange failed",
    );
  }

  sessionStorage.setItem(
    STORAGE.accessToken,
    tokens.access_token,
  );

  sessionStorage.setItem(
    STORAGE.expiresAt,
    String(Date.now() + tokens.expires_in * 1000),
  );

  sessionStorage.removeItem(STORAGE.state);
  sessionStorage.removeItem(STORAGE.verifier);

  window.location.replace("/");
}

function getAccessToken() {
  const token = sessionStorage.getItem(
    STORAGE.accessToken,
  );

  const expiresAt = Number(
    sessionStorage.getItem(STORAGE.expiresAt),
  );

  if (!token || Date.now() >= expiresAt) {
    sessionStorage.removeItem(STORAGE.accessToken);
    sessionStorage.removeItem(STORAGE.expiresAt);
    return null;
  }

  return token;
}

function signOut() {
  sessionStorage.clear();

  const url = new URL(
    "/logout",
    config.cognitoDomain,
  );

  url.search = new URLSearchParams({
    client_id: config.clientId,
    logout_uri: "http://localhost:8000/",
  }).toString();

  window.location.assign(url.toString());
}

async function apiRequest(path, options = {}) {
  const token = getAccessToken();

  if (!token) {
    throw new Error("Please sign in again");
  }

  const response = await fetch(
    `${config.apiBaseUrl}${path}`,
    {
      ...options,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(options.body
          ? { "Content-Type": "application/json" }
          : {}),
        ...options.headers,
      },
    },
  );

  const data = await response.json().catch(
    () => ({}),
  );

  if (!response.ok) {
    throw new Error(
      `${response.status}: ${
        data.error || data.message || "Request failed"
      }`,
    );
  }

  return data;
}

async function getHistory() {
  return apiRequest("/predictions");
}

async function getPrediction(predictionId) {
  return apiRequest(
    `/predictions/${encodeURIComponent(predictionId)}`,
  );
}

async function uploadImage(file) {
  if (!ALLOWED_TYPES.has(file.type)) {
    throw new Error("Unsupported image format");
  }

  if (file.size === 0 || file.size > MAX_IMAGE_BYTES) {
    throw new Error("Image must be between 1 byte and 8 MiB");
  }

  const prediction = await apiRequest(
    "/predictions",
    {
      method: "POST",
      body: JSON.stringify({
        filename: file.name,
        contentType: file.type,
        sizeBytes: file.size,
      }),
    },
  );

  const formData = new FormData();

  for (const [key, value] of Object.entries(
    prediction.upload.fields,
  )) {
    formData.append(key, value);
  }

  formData.append("file", file);

  const uploadResponse = await fetch(
    prediction.upload.url,
    {
      method: "POST",
      body: formData,
    },
  );

  if (!uploadResponse.ok) {
    throw new Error(
      `S3 upload failed: HTTP ${uploadResponse.status}. ` +
      `Prediction ID: ${prediction.predictionId}`,
    );
  }

  return getPrediction(prediction.predictionId);
}

function initializeApplication() {
  const status = document.getElementById("status");
  const panel = document.getElementById("private-panel");
  const results = document.getElementById("results");
  const signup = document.getElementById("signup");
  const signin = document.getElementById("signin");
  const signout = document.getElementById("signout");

  const authenticated = Boolean(getAccessToken());

  status.textContent = authenticated
    ? "Signed in. Ready to upload images."
    : "Not signed in.";

  panel.hidden = !authenticated;
  signup.hidden = authenticated;
  signin.hidden = authenticated;
  signout.hidden = !authenticated;

  signup.addEventListener("click", () => {
    startAuthentication(true).catch(showError);
  });

  signin.addEventListener("click", () => {
    startAuthentication().catch(showError);
  });

  signout.addEventListener("click", signOut);

  document
    .getElementById("history")
    .addEventListener("click", async () => {
      try {
        status.textContent = "Loading history...";
        const history = await getHistory();
        results.textContent = JSON.stringify(
          history,
          null,
          2,
        );
        status.textContent = "History loaded.";
      } catch (error) {
        showError(error);
      }
    });

  document
    .getElementById("upload-form")
    .addEventListener("submit", async (event) => {
      event.preventDefault();

      const file = document.getElementById(
        "image",
      ).files[0];

      if (!file) {
        return;
      }

      try {
        status.textContent = "Uploading image...";

        const result = await uploadImage(file);

        results.textContent = JSON.stringify(
          result,
          null,
          2,
        );

        status.textContent =
          "Image uploaded. Awaiting inference worker.";
      } catch (error) {
        showError(error);
      }
    });

  function showError(error) {
    status.textContent = error.message;
  }
}

if (window.location.pathname.startsWith("/callback")) {
  completeAuthentication().catch((error) => {
    document.getElementById(
      "callback-status",
    ).textContent = error.message;
  });
} else {
  initializeApplication();
}
