window.MANGO_CONFIG = {
  apiBaseUrl: "https://4qftc0a3q4.execute-api.ap-southeast-2.amazonaws.com",
  cognitoDomain: "https://mango-leaf-lab-367869362938-ap-southeast-2.auth.ap-southeast-2.amazoncognito.com",
  cognitoClientId: "3vbseqmofpo7pba78g285ak1d8",
  callbackPath: location.hostname === "localhost" || location.hostname === "127.0.0.1" ? "/callback/" : "/callback/index.html",
  scope: "openid email profile",
  maxFileBytes: 5 * 1024 * 1024
};
