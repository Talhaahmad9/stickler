// Decodes what it can. A stray "%" stays as it is instead of throwing.
function decode(password: string) {
  return password.replace(/(%[0-9a-f]{2})+/gi, (encoded) => {
    try {
      return decodeURIComponent(encoded);
    } catch {
      return encoded; // Not valid UTF-8.
    }
  });
}

export function redactUrl(text: string, url: string) {
  const { password } = new URL(url);
  const secrets = [url, password, decode(password)];
  return secrets
    .filter(Boolean)
    .reduce((clean, secret) => clean.replaceAll(secret, "[hidden]"), text);
}
