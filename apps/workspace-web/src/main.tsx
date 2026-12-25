import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { BASE } from "./api/client";
import { startSession } from "./auth/session";
import { StartupError } from "./components/StartupError";

const root = document.getElementById("root");
if (!root) throw new Error("Missing #root element");

document.body.style.margin = "0";

const app = createRoot(root);
startSession(BASE).then(
  (ready) => {
    if (!ready) return; // on the way to the identity provider
    app.render(
      <StrictMode>
        <App />
      </StrictMode>,
    );
  },
  (error: unknown) => app.render(<StartupError error={error} />),
);
