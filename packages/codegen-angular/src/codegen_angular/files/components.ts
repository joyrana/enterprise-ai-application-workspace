import { Component, effect, ErrorHandler, inject, input, output, signal } from "@angular/core";
import { MatButtonModule } from "@angular/material/button";
import { MAT_DIALOG_DATA, MatDialog, MatDialogModule, MatDialogRef } from "@angular/material/dialog";
import { MatFormFieldModule } from "@angular/material/form-field";
import { MatInputModule } from "@angular/material/input";
import { ROLES } from "./access";
import { deleteRecord, displayName, downloadFile, referenceName, type EntityName } from "./data/entities";
import type { Entity, FileRef } from "./data/store";
import { session, type LiveRecords } from "./live";
import { currentConfig, previewRole, signOut } from "./session";

/** Tells the person when something unexpected went wrong, instead of failing silently. */
export class AppErrors implements ErrorHandler {
  static readonly failed = signal(false);

  handleError(error: unknown): void {
    console.error(error);
    AppErrors.failed.set(true);
  }
}

@Component({
  selector: "app-reference-name",
  template: "{{ name() }}",
})
export class ReferenceName {
  readonly entity = input.required<EntityName>();
  readonly id = input.required<string | null>();
  protected readonly name = signal("…");

  constructor() {
    effect((onCleanup) => {
      const [entity, id] = [this.entity(), this.id()];
      let current = true;
      onCleanup(() => {
        current = false;
      });
      if (!id) return this.name.set("—");
      void referenceName(entity, id).then((name) => {
        if (current) this.name.set(name);
      });
    });
  }
}

@Component({
  selector: "app-file-link",
  imports: [MatButtonModule],
  template: `
    @if (file(); as f) {
      <button mat-button type="button" [attr.aria-label]="'Download ' + f.name" (click)="download(f)">
        {{ f.name }}
      </button>
      @if (error()) {
        <span role="alert">{{ error() }}</span>
      }
    } @else {
      —
    }
  `,
})
export class FileLink {
  readonly file = input.required<FileRef | null>();
  protected readonly error = signal("");

  protected async download(file: FileRef): Promise<void> {
    try {
      await downloadFile(file);
      this.error.set("");
    } catch (e) {
      this.error.set(e instanceof Error ? e.message : "The download failed.");
    }
  }
}

/** Emits the chosen file, null to remove the stored one, or undefined to leave it alone. */
@Component({
  selector: "app-file-field",
  template: `
    <label class="file-field">
      <span>{{ label() }}{{ required() ? " *" : "" }}</span>
      <input #file type="file" (change)="picked.emit(file.files?.[0])" />
    </label>
    @if (current(); as stored) {
      <p class="subtle">Current file: {{ stored.name }}</p>
      @if (!required()) {
        <label class="subtle">
          <input #remove type="checkbox" (change)="picked.emit(remove.checked ? null : file.files?.[0])" />
          Remove the current file
        </label>
      }
    }
  `,
})
export class FileField {
  readonly label = input.required<string>();
  readonly required = input(false);
  readonly current = input<FileRef | null>(null);
  readonly picked = output<File | null | undefined>();
}

interface DeleteRequest {
  entity: EntityName;
  record: Entity;
  name: string;
}

@Component({
  imports: [MatButtonModule, MatDialogModule],
  template: `
    <h2 mat-dialog-title>Delete {{ request.name }}?</h2>
    <mat-dialog-content>
      @if (error()) {
        <p role="alert">{{ error() }}</p>
      } @else {
        <p>This cannot be undone.</p>
      }
    </mat-dialog-content>
    <mat-dialog-actions>
      <button mat-button type="button" mat-dialog-close>Keep</button>
      <button mat-flat-button type="button" class="danger" (click)="confirm()">Delete</button>
    </mat-dialog-actions>
  `,
})
class DeleteDialog {
  protected readonly request = inject<DeleteRequest>(MAT_DIALOG_DATA);
  protected readonly error = signal("");
  private readonly dialog = inject<MatDialogRef<DeleteDialog>>(MatDialogRef);

  protected async confirm(): Promise<void> {
    try {
      await deleteRecord(this.request.entity, this.request.record);
      this.dialog.close();
    } catch (e) {
      this.error.set(e instanceof Error ? e.message : "Deleting failed.");
    }
  }
}

/** A delete button that asks first. */
@Component({
  selector: "app-confirm-delete",
  imports: [MatButtonModule],
  template: `
    <button mat-stroked-button type="button" [attr.aria-label]="'Delete ' + name()" (click)="ask()">Delete</button>
  `,
})
export class ConfirmDelete {
  readonly entity = input.required<EntityName>();
  readonly record = input.required<Entity>();
  private readonly dialogs = inject(MatDialog);

  protected name(): string {
    return displayName(this.entity(), this.record());
  }

  protected ask(): void {
    const data: DeleteRequest = { entity: this.entity(), record: this.record(), name: this.name() };
    this.dialogs.open(DeleteDialog, { data });
  }
}

@Component({
  selector: "app-search-records",
  imports: [MatFormFieldModule, MatInputModule],
  template: `
    <mat-form-field appearance="outline" subscriptSizing="dynamic">
      <mat-label>Search {{ label() }}</mat-label>
      <input #text matInput type="search" (input)="search(text.value)" />
    </mat-form-field>
  `,
})
export class SearchRecords {
  readonly records = input.required<LiveRecords>();
  readonly label = input.required<string>();
  private timer: ReturnType<typeof setTimeout> | undefined;

  protected search(text: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.records().search(text), 250);
  }
}

@Component({
  selector: "app-pages",
  imports: [MatButtonModule],
  template: `
    @if (records().page() > 1 || records().hasNext()) {
      <nav [attr.aria-label]="label() + ' pages'">
        <button mat-button type="button" [disabled]="records().page() === 1" (click)="records().previous()">
          Previous
        </button>
        <span role="status">Page {{ records().page() }}</span>
        <button mat-button type="button" [disabled]="!records().hasNext()" (click)="records().next()">Next</button>
      </nav>
    }
  `,
})
export class Pages {
  readonly records = input.required<LiveRecords>();
  readonly label = input.required<string>();
}

@Component({
  selector: "app-session-bar",
  imports: [MatButtonModule],
  template: `
    @if (session().preview) {
      <p class="subtle">Preview: records stay in this browser.</p>
      @if (roles.length > 0) {
        <select #role aria-label="View as" (change)="view(role.value)">
          <option value="">All roles</option>
          @for (r of roles; track r.id) {
            <option [value]="r.id">{{ r.name }}</option>
          }
        </select>
      }
    } @else if (session().user) {
      <p class="subtle">Signed in as {{ session().user }}</p>
      @if (canSignOut) {
        <button mat-button type="button" (click)="leave()">Sign out</button>
      }
    }
  `,
})
export class SessionBar {
  protected readonly session = session;
  protected readonly roles = ROLES;
  protected readonly canSignOut = currentConfig().oidc !== undefined;

  protected view(role: string): void {
    previewRole(role);
  }

  protected leave(): void {
    void signOut();
  }
}
