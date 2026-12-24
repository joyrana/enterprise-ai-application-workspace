import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { startSession } from "./session";

const container = document.getElementById("root");
if (!container) throw new Error("missing #root");
const root = createRoot(container);

startSession().then(
  (ready) => {
    if (!ready) return; // on the way to the identity provider
    root.render(
      <StrictMode>
        <ErrorBoundary>
          <App />
        </ErrorBoundary>
      </StrictMode>,
    );
  },
  (error: unknown) => {
    console.error(error);
    root.render(
      <div role="alert">
        <h1>The app could not start</h1>
        <p>{error instanceof Error ? error.message : "Sign-in failed."}</p>
        <a href="/">Try again</a>
      </div>,
    );
  },
);
