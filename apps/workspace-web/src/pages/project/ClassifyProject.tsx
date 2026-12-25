import {
  Button,
  Field,
  MessageBar,
  MessageBarBody,
  MessageBarTitle,
  Select,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import { useState } from "react";
import { api, type SpecRevision, type SpecUpdate } from "../../api/client";
import { currentSession } from "../../auth/session";
import { usePermissions } from "../../auth/projectRole";
import { ProblemMessage } from "../../components/ProblemMessage";

const useStyles = makeStyles({
  form: { display: "flex", gap: tokens.spacingHorizontalS, alignItems: "end", flexWrap: "wrap" },
});

const LEVELS = ["public", "internal", "confidential", "restricted"] as const;

/** A remote model may only see projects a person has classified as public or internal (ADR-0022). */
export function ClassifyProject({
  projectId,
  revision,
  etag,
  onSaved,
}: {
  projectId: string;
  revision: SpecRevision;
  etag: string;
  onSaved: (next: { revision: SpecRevision; etag: string }) => void;
}) {
  const styles = useStyles();
  const { canEdit } = usePermissions();
  const [level, setLevel] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const spec = structuredClone(revision.spec) as unknown as Record<string, unknown>;
      const security = (spec.security ?? {}) as Record<string, unknown>;
      spec.security = {
        ...security,
        classification: {
          value: level,
          status: "proposed",
          provenance: { source: "user", actor: currentSession().user },
          confirmed_by: null,
        },
      };
      const body = { spec, change_summary: `Classified as ${level}` } as unknown as SpecUpdate;
      onSaved(await api.saveSpec(projectId, body, etag));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <MessageBar intent="warning" layout="multiline">
      <MessageBarBody>
        <MessageBarTitle>Classify this project first</MessageBarTitle>
        The configured model runs outside your network. AI runs stay off until someone states how sensitive this
        project&apos;s data is. Only public and internal projects may use a remote model.
        {canEdit && (
          <div className={styles.form}>
            <Field label="Data classification">
              <Select value={level} onChange={(_, data) => setLevel(data.value)}>
                <option value="">Choose…</option>
                {LEVELS.map((l) => (
                  <option key={l} value={l}>
                    {l}
                  </option>
                ))}
              </Select>
            </Field>
            <Button appearance="primary" disabled={busy || !level} onClick={() => void save()}>
              {busy ? "Saving…" : "Save classification"}
            </Button>
          </div>
        )}
        {error !== null && <ProblemMessage error={error} />}
      </MessageBarBody>
    </MessageBar>
  );
}
