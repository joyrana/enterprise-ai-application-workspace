import { ErrorHandler, provideBrowserGlobalErrorListeners, provideZonelessChangeDetection } from "@angular/core";
import { bootstrapApplication } from "@angular/platform-browser";
import { provideRouter } from "@angular/router";
import { App } from "./app/app";
import { routes } from "./app/app.routes";
import { AppErrors } from "./app/components";
import { startSession } from "./app/session";

async function start(): Promise<void> {
  if (!(await startSession())) return; // on the way to the identity provider
  await bootstrapApplication(App, {
    providers: [
      provideZonelessChangeDetection(),
      provideBrowserGlobalErrorListeners(),
      provideRouter(routes),
      { provide: ErrorHandler, useClass: AppErrors },
    ],
  });
}

start().catch((error: unknown) => {
  console.error(error);
  const message = document.createElement("div");
  message.setAttribute("role", "alert");
  message.textContent = `The app could not start. ${error instanceof Error ? error.message : "Sign-in failed."}`;
  document.body.replaceChildren(message);
});
