import {
  Body1,
  Button,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  DialogTrigger,
  Field,
  Input,
} from "@fluentui/react-components";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import { ProblemMessage } from "../../components/ProblemMessage";

/** Deletes the project after the person types its name. An organization admin can restore it. */
export function DeleteProject({ projectId, name }: { projectId: string; name: string }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const remove = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteProject(projectId, typed.trim());
      navigate("/projects");
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(_, data) => {
        setOpen(data.open);
        setTyped("");
        setError(null);
      }}
    >
      <DialogTrigger disableButtonEnhancement>
        <Button>Delete project…</Button>
      </DialogTrigger>
      <DialogSurface>
        <DialogBody>
          <DialogTitle>Delete “{name}”?</DialogTitle>
          <DialogContent>
            <Body1 as="p">
              The project disappears for everyone and its AI runs and builds stop. An organization admin can restore it
              for a limited time. After that it is removed for good. The audit trail is kept.
            </Body1>
            <Field label="Type the project's name to confirm">
              <Input value={typed} onChange={(_, data) => setTyped(data.value)} />
            </Field>
            {error !== null && <ProblemMessage error={error} />}
          </DialogContent>
          <DialogActions>
            <DialogTrigger disableButtonEnhancement>
              <Button>Cancel</Button>
            </DialogTrigger>
            <Button appearance="primary" disabled={busy || typed.trim() !== name} onClick={() => void remove()}>
              {busy ? "Deleting…" : "Delete project"}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}
