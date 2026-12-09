// Relative by default -- same-origin requests the Vite dev server proxies
// to the backend container (see vite.config.js), so this works whether the
// page was reached as localhost:5173 or a Tailscale address. Only set
// VITE_API_URL to something absolute if you're not going through that
// dev-server proxy (e.g. a production build served separately from the API).
export const API_URL = import.meta.env.VITE_API_URL ?? "";

async function request(path, options) {
  const res = await fetch(`${API_URL}${path}`, options);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `${res.status} ${res.statusText}`);
  }
  return res;
}

export async function getJson(path) {
  const res = await request(path);
  return res.json();
}

export async function putJson(path, body) {
  const res = await request(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

export async function postForm(path, formData) {
  const res = await request(path, { method: "POST", body: formData });
  return res.json();
}

export async function postJson(path, body) {
  const res = await request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

export async function patchJson(path, body) {
  const res = await request(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}
