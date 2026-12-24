import {
  Body1,
  Button,
  Caption1,
  Field,
  MessageBar,
  MessageBarBody,
  MessageBarTitle,
  Spinner,
  Subtitle1,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Textarea,
  Title2,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import { type ReactNode, useEffect, useState } from "react";
import { ApiError, api, type DeletedProjects, type Usage } from "../api/client";
import { ProblemMessage } from "../components/ProblemMessage";
import { formatDateTime } from "../format";
import { useAsync } from "../hooks/useAsync";

const useStyles = makeStyles({
  root: { display: "grid", gap: tokens.spacingVerticalXXL, maxWidth: "960px" },
  section: { display: "grid", gap: tokens.spacingVerticalM },
  editor: { fontFamily: tokens.fontFamilyMonospace, fontSize: tokens.fontSizeBase200, minHeight: "260px" },
  actions: { display: "flex", gap: tokens.spacingHorizontalS, flexWrap: "wrap" },
  list: { margin: 0, paddingLeft: tokens.spacingHorizontalL },
});

const POLICY_EXAMPLE = {
  rules: [
    { id: "no-file-uploads", kind: "forbidden-components", constructs: ["field:file"] },
    { id: "small-forms", kind: "max-form-fields", max: 20, severity: "warning" },
    { id: "pii", kind: "sensitive-fields", name_patterns: ["email", "ssn"], minimum: "confidential" },
  ],
};

const THEME_EXAMPLE = {
  items: [{ id: "acme", name: "Acme", base: "fluent2", brand_color: "#8a1538", font_family: "Segoe UI, sans-serif" }],
};

const ACCESS_EXAMPLE = { default_project_role: "none", require_second_approver: true };

const KINDS = [
  "allowed-frameworks (frameworks)",
  "allowed-design-systems (ids)",
  "forbidden-components (constructs, e.g. field:file, stat)",
  "max-form-fields (max)",
  "acceptance-criteria-required",
  "confirmed-requirements-only",
  "sensitive-fields (name_patterns, minimum classification)",
  "entity-naming (pattern)",
  "required-screen-states (states)",
];

interface Versioned<T> {
  version: number;
  value: T;
  note: string;
}

/** A JSON document saved with If-Match: "vN" (organization policies and brand themes). */
function VersionedJsonEditor<T>({
  id,
  title,
  description,
  label,
  example,
  load,
  save,
  children,
}: {
  id: string;
  title: string;
  description: string;
  label: string;
  example: unknown;
  load: (signal: AbortSignal) => Promise<Versioned<T>>;
  save: (value: unknown, version: number) => Promise<Versioned<T>>;
  children?: ReactNode;
}) {
  const styles = useStyles();
  const { state, setData } = useAsync<Versioned<T>>(load, id);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const loaded = state.status === "success" ? state.data : null;

  useEffect(() => {
    if (loaded) setText(JSON.stringify(loaded.value, null, 2));
  }, [loaded]);

  const submit = async () => {
    if (!loaded) return;
    setError(null);
    setSaved(false);
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch {
      setError(new ApiError({ type: "urn:workspace:error:json", title: "The JSON is not valid", status: 0 }));
      return;
    }
    setBusy(true);
    try {
      setData(await save(parsed, loaded.version));
      setSaved(true);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className={styles.section} aria-labelledby={`${id}-heading`}>
      <Subtitle1 as="h2" id={`${id}-heading`}>
        {title}
      </Subtitle1>
      <Body1>{description}</Body1>
      {state.status === "loading" && <Spinner size="tiny" label={`Loading ${title.toLowerCase()}`} />}
      {state.status === "error" && <ProblemMessage error={state.error} />}
      {loaded && (
        <>
          <Caption1>{loaded.note}</Caption1>
          <Field label={label}>
            <Textarea
              className={styles.editor}
              value={text}
              resize="vertical"
              onChange={(_, data) => {
                setText(data.value);
                setSaved(false);
              }}
            />
          </Field>
          <div className={styles.actions}>
            <Button appearance="primary" disabled={busy} onClick={() => void submit()}>
              {busy ? "Saving…" : `Save ${title.toLowerCase()}`}
            </Button>
            <Button onClick={() => setText(JSON.stringify(example, null, 2))}>Insert example</Button>
          </div>
          {saved && (
            <MessageBar intent="success" role="status">
              <MessageBarBody>Saved as version {loaded.version}.</MessageBarBody>
            </MessageBar>
          )}
          {error !== null && <ProblemMessage error={error} />}
        </>
      )}
      {children}
    </section>
  );
}

function note(version: number, updatedBy?: string | null): string {
  if (version === 0) return "Nothing saved yet.";
  return updatedBy ? `Version ${version}, last changed by ${updatedBy}.` : `Version ${version}.`;
}

/** What the organization's AI runs used, against its daily limit (ADR-0024). */
function UsageSection() {
  const styles = useStyles();
  const { state, reload } = useAsync<Usage>((signal) => api.getUsage(signal), "usage");
  const number = (n: number) => n.toLocaleString();
  return (
    <section className={styles.section} aria-labelledby="usage-heading">
      <Subtitle1 as="h2" id="usage-heading">
        AI usage
      </Subtitle1>
      {state.status === "loading" && <Spinner size="tiny" label="Loading usage" />}
      {state.status === "error" && <ProblemMessage error={state.error} onRetry={reload} />}
      {state.status === "success" && (
        <>
          <Body1>
            {number(state.data.used_today)} tokens today
            {state.data.daily_token_limit > 0
              ? ` of ${number(state.data.daily_token_limit)}. The limit resets at midnight UTC.`
              : ". There is no daily limit."}
          </Body1>
          {state.data.days.length > 0 && (
            <Table aria-label="AI usage per day" size="small">
              <TableHeader>
                <TableRow>
                  <TableHeaderCell>Day (UTC)</TableHeaderCell>
                  <TableHeaderCell>Runs</TableHeaderCell>
                  <TableHeaderCell>Tokens</TableHeaderCell>
                  <TableHeaderCell>Estimated cost (USD)</TableHeaderCell>
                </TableRow>
              </TableHeader>
              <TableBody>
                {state.data.days.map((d) => (
                  <TableRow key={d.day}>
                    <TableCell>{d.day}</TableCell>
                    <TableCell>{number(d.runs)}</TableCell>
                    <TableCell>{number(d.tokens)}</TableCell>
                    <TableCell>{d.cost_usd > 0 ? d.cost_usd.toFixed(2) : "No prices configured"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </>
      )}
    </section>
  );
}

/** Deleted projects can be restored until retention removes them (ADR-0022). */
function DeletedProjectsSection() {
  const styles = useStyles();
  const { state, reload } = useAsync<DeletedProjects>((signal) => api.listDeletedProjects(signal), "deleted-projects");
  const [error, setError] = useState<unknown>(null);
  const restore = (id: string) => api.restoreProject(id).then(reload, setError);
  return (
    <section className={styles.section} aria-labelledby="deleted-heading">
      <Subtitle1 as="h2" id="deleted-heading">
        Deleted projects
      </Subtitle1>
      {state.status === "loading" && <Spinner size="tiny" label="Loading deleted projects" />}
      {state.status === "error" && <ProblemMessage error={state.error} onRetry={reload} />}
      {state.status === "success" && state.data.items.length === 0 && <Body1>None that can still be restored.</Body1>}
      {state.status === "success" && state.data.items.length > 0 && (
        <ul className={styles.list}>
          {state.data.items.map((p) => (
            <li key={p.id}>
              {p.name}{" "}
              <Caption1>
                deleted {p.deleted_at ? formatDateTime(p.deleted_at) : ""} by {p.deleted_by}
              </Caption1>{" "}
              <Button size="small" aria-label={`Restore ${p.name}`} onClick={() => void restore(p.id)}>
                Restore
              </Button>
            </li>
          ))}
        </ul>
      )}
      {error !== null && <ProblemMessage error={error} />}
    </section>
  );
}

/** Organization policies (ADR-0018) and brand themes; only organization admins can change them. */
export function OrganizationPage() {
  const styles = useStyles();
  return (
    <div className={styles.root}>
      <Title2 as="h1">Organization</Title2>
      <VersionedJsonEditor
        id="access"
        title="Access settings"
        label="Access (JSON)"
        description="default_project_role is what members of the organization may do in projects they were not added to: none, viewer, editor or approver. With require_second_approver on, nobody can confirm something they wrote or requested themselves."
        example={ACCESS_EXAMPLE}
        load={async (signal) => {
          const a = await api.getOrgAccess(signal);
          return { version: a.version, value: a.access, note: note(a.version) };
        }}
        save={async (value, version) => {
          const a = await api.saveOrgAccess(value, version);
          return { version: a.version, value: a.access, note: note(a.version) };
        }}
      />
      <VersionedJsonEditor
        id="policies"
        title="Policies"
        label="Policy (JSON)"
        description="Rules every project is checked against. Rules with severity “error” block code generation and builds until the specification complies; “warning” rules are reported."
        example={POLICY_EXAMPLE}
        load={async (signal) => {
          const p = await api.getOrgPolicies(signal);
          return { version: p.version, value: p.policy, note: note(p.version, p.updated_by) };
        }}
        save={async (value, version) => {
          const p = await api.saveOrgPolicies(value, version);
          return { version: p.version, value: p.policy, note: note(p.version, p.updated_by) };
        }}
      >
        <MessageBar intent="info" layout="multiline">
          <MessageBarBody>
            <MessageBarTitle>Rule kinds</MessageBarTitle>
            <ul className={styles.list} aria-label="Rule kinds">
              {KINDS.map((kind) => (
                <li key={kind}>{kind}</li>
              ))}
            </ul>
          </MessageBarBody>
        </MessageBar>
      </VersionedJsonEditor>
      <VersionedJsonEditor
        id="themes"
        title="Brand themes"
        label="Brand themes (JSON)"
        description="Your brand on top of Fluent 2 or Material 3. A project uses one by setting design_system.id to “org-<id>”. Brand colours must reach 4.5:1 contrast with white text."
        example={THEME_EXAMPLE}
        load={async (signal) => {
          const t = await api.getOrgThemes(signal);
          return { version: t.version, value: t.themes, note: note(t.version) };
        }}
        save={async (value, version) => {
          const t = await api.saveOrgThemes(value, version);
          return { version: t.version, value: t.themes, note: note(t.version) };
        }}
      />
      <UsageSection />
      <DeletedProjectsSection />
    </div>
  );
}
