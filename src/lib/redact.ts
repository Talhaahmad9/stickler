export function redactUrl(text: string, url: string) {
  const { password } = new URL(url);
  const secrets = [url, password, decodeURIComponent(password)];
  return secrets
    .filter(Boolean)
    .reduce((clean, secret) => clean.replaceAll(secret, "[hidden]"), text);
}
