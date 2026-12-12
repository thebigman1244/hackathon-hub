import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";

export default defineConfig({
  build: {
    rolldownOptions: {
      input: {
        dashboard: fileURLToPath(new URL("./index.html", import.meta.url)),
        companion: fileURLToPath(new URL("./companion.html", import.meta.url)),
      },
    },
  },
  server: {
    host: "127.0.0.1",
    strictPort: true,
    proxy: { "/api": `http://127.0.0.1:${process.env.HACKATHON_PORT || "8000"}` },
  },
});
