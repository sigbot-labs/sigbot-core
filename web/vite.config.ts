import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { federation } from "@module-federation/vite";
export default defineConfig({
  plugins: [
    react(),
    federation({
      name: "sigbot_host",
      shareStrategy: "loaded-first",
      remotes: {
        authguard: {
          type: "module",
          name: "authguard",
          entry: "/auth/assets/authguard-remoteEntry.js",
        },
      },
      shared: {
        react: { singleton: true, requiredVersion: "19.3.0" },
        "react-dom": { singleton: true, requiredVersion: "19.3.0" },
        "react/jsx-runtime": { singleton: true, requiredVersion: "19.3.0" },
      },
      dts: false,
    }),
  ],
  build: { target: "esnext" },
  server: {
    proxy: {
      "/api": {
        target: process.env.VITE_API_TARGET ?? "http://127.0.0.1:9000",
        changeOrigin: false,
      },
      "/auth": {
        target: process.env.VITE_AUTH_TARGET ?? "http://127.0.0.1:9000",
        changeOrigin: false,
      },
    },
  },
});
