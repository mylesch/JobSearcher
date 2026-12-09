import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Optional, for reaching the dev server over Tailscale from another machine
// on the tailnet -- set in .env (gitignored), never hardcoded here, so a
// device/machine name never ends up in git. See README.md "Running the app".
const tailscaleHostname = process.env.TAILSCALE_HOSTNAME;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    host: true,
    port: 5173,
    strictPort: true,
    // The browser only ever calls relative /api/... paths (see src/api.js),
    // proxied here to the backend container over the Docker network -- not
    // a literal host:port baked into the page. That's what makes this work
    // the same whether the page was reached via localhost:5173 or, e.g.,
    // a Tailscale address: the browser never makes a cross-origin request,
    // so there's no hostname to get wrong and no CORS to configure for it.
    proxy: {
      "/api": {
        target: "http://backend:8000",
        changeOrigin: true,
      },
    },
    ...(tailscaleHostname ? { allowedHosts: [".ts.net", tailscaleHostname] } : {}),
    // Only needed if fronting this with `tailscale serve` (HTTPS on 8443) and
    // HMR's websocket doesn't otherwise find its way back -- see README.md.
    ...(process.env.TAILSCALE_SERVE ? { hmr: { clientPort: 8443 } } : {}),
  },
});
