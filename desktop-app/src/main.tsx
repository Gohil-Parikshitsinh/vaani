import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { Overlay } from "./overlay/Overlay";
import { currentWindowLabel } from "./overlay/windowLabel";
import "./styles/theme.css";

const container = document.getElementById("root");
if (!container) {
  throw new Error("#root element not found");
}

// Both the main window and the overlay window (src-tauri/src/overlay.rs) load this exact same
// bundle; which one renders here is decided by the Tauri window label, not a route/URL --
// see src/overlay/windowLabel.ts and the overlay module's own doc comment for why.
void currentWindowLabel().then((label) => {
  const root = createRoot(container);
  root.render(
    <StrictMode>{label === "overlay" ? <Overlay /> : <App />}</StrictMode>,
  );
});
