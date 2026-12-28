import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// В разработке запросы /api уходят на локальный FastAPI
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes("/node_modules/")) return;
          if (id.includes("/@mantine/dates/") || id.includes("/dayjs/")) return "calendar";
          if (id.includes("/@mantine/") || id.includes("/@floating-ui/")) return "ui";
          if (/\/node_modules\/(react|react-dom|react-router|react-router-dom|scheduler)\//.test(id)) return "react";
          if (id.includes("/@tanstack/")) return "query";
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: { "/api": process.env.API_URL ?? "http://localhost:8000" },
  },
});
