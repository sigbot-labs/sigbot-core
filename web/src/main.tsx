import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { AuthguardRuntime } from "./lib/authguard";
import "./styles.css";
import "./design/tokens.css";
import "./theme.css";
await AuthguardRuntime.initialize();
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
