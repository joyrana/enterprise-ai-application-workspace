import { Component, computed, inject, signal } from "@angular/core";
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from "@angular/router";
import { AppErrors, SessionBar } from "./components";
import { allowedPath } from "./live";

const TITLE = "/* title */";
const LINKS: readonly { path: string; label: string }[] = [/* links */];

@Component({
  selector: "app-root",
  imports: [RouterLink, RouterLinkActive, RouterOutlet, SessionBar],
  template: `
    <header class="app-header"><span class="app-title">{{ title }}</span></header>
    <div class="app-body">
      <div class="app-side">
        <nav class="app-nav" aria-label="Screens">
          <ul>
            @for (link of links(); track link.path) {
              <li>
                <a
                  [routerLink]="link.path"
                  routerLinkActive="active"
                  [routerLinkActiveOptions]="{ exact: true }"
                  ariaCurrentWhenActive="page"
                >
                  {{ link.label }}
                </a>
              </li>
            }
          </ul>
        </nav>
        <app-session-bar />
      </div>
      <main>
        @if (failed()) {
          <div class="message message-error" role="alert">
            Something went wrong on this page. Reload it to continue; what you saved is safe.
          </div>
        }
        @if (blocked()) {
          <div class="message message-warning" role="status">Your role does not give you access to this page.</div>
        } @else {
          <router-outlet />
        }
      </main>
    </div>
  `,
})
export class App {
  protected readonly title = TITLE;
  protected readonly links = computed(() => LINKS.filter((link) => allowedPath(link.path)));
  protected readonly failed = AppErrors.failed.asReadonly();
  private readonly path = signal("");
  protected readonly blocked = computed(() => !allowedPath(this.path()));

  constructor() {
    inject(Router).events.subscribe((event) => {
      if (event instanceof NavigationEnd) this.path.set(event.urlAfterRedirects.split(/[?#]/)[0] ?? "");
    });
  }
}
