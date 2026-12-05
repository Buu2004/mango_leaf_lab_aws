(() => {
  "use strict";
  const cfg = () => window.MANGO_CONFIG || {};
  const tokenKey = "mango_lab_auth_v1";
  const verifierKey = "mango_lab_pkce_verifier";
  const stateKey = "mango_lab_oauth_state";
  const redirectUri = () => location.origin + (cfg().callbackPath || "/callback/index.html");
  const base64url = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  const randomString = () => base64url(crypto.getRandomValues(new Uint8Array(48)));
  function domain() {
    const value = String(cfg().cognitoDomain || "").trim();
    if (!value || value.startsWith("REPLACE_")) throw new Error("Configure the Cognito domain in config.js first.");
    return value.startsWith("https://") ? value.replace(/\/$/, "") : `https://${value.replace(/^http:\/\//, "").replace(/\/$/, "")}`;
  }
  function clientId() {
    const value = String(cfg().cognitoClientId || "").trim();
    if (!value || value.startsWith("REPLACE_")) throw new Error("Configure the Cognito app client ID in config.js first.");
    return value;
  }
  function getStored() {
    try { return JSON.parse(sessionStorage.getItem(tokenKey) || "null"); } catch { return null; }
  }
  function parseJwt(token) {
    try {
      const payload = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      return JSON.parse(atob(payload.padEnd(Math.ceil(payload.length / 4) * 4, "=")));
    } catch { return {}; }
  }
  async function login() {
    const verifier = randomString();
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
    const state = randomString();
    sessionStorage.setItem(verifierKey, verifier);
    sessionStorage.setItem(stateKey, state);
    const params = new URLSearchParams({
      response_type: "code", client_id: clientId(), redirect_uri: redirectUri(),
      scope: cfg().scope || "openid email profile", code_challenge_method: "S256",
      code_challenge: base64url(digest), state
    });
    location.assign(`${domain()}/oauth2/authorize?${params.toString()}`);
  }
  async function tokenRequest(params) {
    const response = await fetch(`${domain()}/oauth2/token`, {
      method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: params.toString(), cache: "no-store"
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error_description || data.error || "Could not complete Cognito authentication.");
    return data;
  }
  async function finishLogin() {
    const query = new URLSearchParams(location.search);
    if (query.has("error")) throw new Error(query.get("error_description") || query.get("error"));
    const code = query.get("code");
    const state = query.get("state");
    const verifier = sessionStorage.getItem(verifierKey);
    if (!code || !state || !verifier || state !== sessionStorage.getItem(stateKey)) throw new Error("The sign-in response failed its state/PKCE check. Please sign in again.");
    const data = await tokenRequest(new URLSearchParams({ grant_type: "authorization_code", client_id: clientId(), code, redirect_uri: redirectUri(), code_verifier: verifier }));
    saveTokens(data);
    sessionStorage.removeItem(verifierKey);
    sessionStorage.removeItem(stateKey);
    location.replace(`${location.origin}/#workspace`);
  }
  function saveTokens(data, previous) {
    const old = previous || getStored() || {};
    sessionStorage.setItem(tokenKey, JSON.stringify({
      access_token: data.access_token, id_token: data.id_token || old.id_token,
      refresh_token: data.refresh_token || old.refresh_token,
      expires_at: Date.now() + (Number(data.expires_in) || 3600) * 1000
    }));
  }
  async function accessToken() {
    const stored = getStored();
    if (!stored?.access_token) return null;
    if (Date.now() < stored.expires_at - 60000) return stored.access_token;
    if (!stored.refresh_token) { logout(); return null; }
    try {
      const data = await tokenRequest(new URLSearchParams({ grant_type: "refresh_token", client_id: clientId(), refresh_token: stored.refresh_token }));
      saveTokens(data, stored);
      return data.access_token;
    } catch { logout(); return null; }
  }
  function signedIn() { return Boolean(getStored()?.access_token); }
  function user() {
    const stored = getStored();
    if (!stored) return null;
    const id = parseJwt(stored.id_token || "");
    return { display: id.email?.split("@")[0] || id.name || "Researcher", email: id.email || "" };
  }
  function logout() { sessionStorage.removeItem(tokenKey); sessionStorage.removeItem(verifierKey); sessionStorage.removeItem(stateKey); }
  window.MangoAuth = { login, finishLogin, accessToken, signedIn, user, logout };
})();
