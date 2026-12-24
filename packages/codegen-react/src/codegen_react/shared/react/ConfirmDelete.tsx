import {
  Button,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  DialogTrigger,
} from "@fluentui/react-components";
import { useState } from "react";

/** Destructive actions are confirmed in a dialog (ADR-0014). */
export function ConfirmDelete({ name, onConfirm }: { name: string; onConfirm: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const change = (next: boolean) => {
    setError(null);
    setOpen(next);
  };
  const confirm = async () => {
    try {
      await onConfirm();
      change(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Deleting failed.");
    }
  };
  return (
    <Dialog open={open} onOpenChange={(_, data) => change(data.open)}>
      <DialogTrigger disableButtonEnhancement>
        <Button size="small" aria-label={`Delete ${name}`}>
          Delete
        </Button>
      </DialogTrigger>
      <DialogSurface>
        <DialogBody>
          <DialogTitle>{`Delete ${name}?`}</DialogTitle>
          <DialogContent>{error ? <span role="alert">{error}</span> : "This cannot be undone."}</DialogContent>
          <DialogActions>
            <DialogTrigger disableButtonEnhancement>
              <Button appearance="secondary">Keep</Button>
            </DialogTrigger>
            <Button appearance="primary" onClick={() => void confirm()}>
              Delete
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
