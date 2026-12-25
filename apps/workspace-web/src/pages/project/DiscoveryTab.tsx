import {
  Badge,
  Body1,
  Button,
  Caption1,
  Field,
  MessageBar,
  MessageBarActions,
  MessageBarBody,
  MessageBarTitle,
  Radio,
  RadioGroup,
  Select,
  Spinner,
  Subtitle2,
  Switch,
  Textarea,
  makeStyles,
  mergeClasses,
  tokens,
} from "@fluentui/react-components";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  api,
  type AiStatus,
  type ApplyRunResult,
  type DecisionValue,
  type Run,
  type SafetyScan,
  type SkillInfo,
  type SpecRevision,
  type Workflow,
} from "../../api/client";
import { usePermissions } from "../../auth/projectRole";
import { ProblemMessage } from "../../components/ProblemMessage";
import { formatDateTime } from "../../format";
import { ClassifyProject } from "./ClassifyProject";
import { WorkflowProgress } from "./WorkflowProgress";
import { GROUP_LABELS, OUTCOME_LABELS, viewProposal, type ProposalGroup, type ProposalView } from "./proposals";

const MAX_CHARS = 8000;
const GROUP_ORDER: ProposalGroup[] = [
  "facts",
  "personas",
  "requirements",
  "criteria",
  "screens",
  "assumptions",
  "questions",
  "other",
];
const AUTO = "";
const PIPELINE_ID = "requirements-pipeline";

const PRECONDITION_LABELS: Record<string, string> = {
  "/functional_requirements": "functional requirements",
  "/objective": "a business objective",
  "/personas": "personas",
};

const SIGNAL_LABELS: Record<string, string> = {
  instruction_override: "tries to override the AI's rules",
  role_reassignment: "tries to give the AI a different role",
  prompt_exfiltration: "asks the AI to reveal its instructions",
  template_markup: "contains chat-template or delimiter markup",
  workflow_tampering: "tries to confirm or approve proposals automatically",
  output_directive: "tells the AI what to output",
};

/** Screen the request as the person types (debounced). The server owns the detector. */
function useInjectionScan(text: string, delayMs: number): SafetyScan | null {
  const [scan, setScan] = useState<SafetyScan | null>(null);
  useEffect(() => {
    const trimmed = text.trim();
    if (!trimmed || trimmed.length > MAX_CHARS) {
      setScan(null);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      api.scanText(trimmed, controller.signal).then(
        (result) => setScan(result),
        () => undefined, // screening is advisory; the run records its own scan
      );
    }, delayMs);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [text, delayMs]);
  return scan;
}

function InjectionWarning({ scan, phase }: { scan: SafetyScan; phase: "draft" | "run" }) {
  const styles = useStyles();
  const findings = [...new Set(scan.signals.map((s) => SIGNAL_LABELS[s.kind] ?? s.kind))];
  const excerpts = [...new Set(scan.signals.map((s) => s.excerpt))];
  return (
    <MessageBar intent="warning" layout="multiline">
      <MessageBarBody>
        <MessageBarTitle>
          {phase === "draft"
            ? "This text looks like it contains instructions to the AI"
            : "This request contained text that looks like instructions to the AI"}
        </MessageBarTitle>
        It {findings.join("; ")}. The model is told to treat it as data, but small models sometimes follow it anyway.{" "}
        {phase === "draft"
          ? "You can still run it; proposals that repeat this text will be marked."
          : "Proposals that repeat this text are marked and start as Reject."}
        <ul className={styles.list} aria-label="Flagged text">
          {excerpts.map((excerpt) => (
            <li key={excerpt}>
              <q>{excerpt}</q>
            </li>
          ))}
        </ul>
      </MessageBarBody>
    </MessageBar>
  );
}

function routingLabel(run: Run, skills: SkillInfo[]): string | null {
  const routing = run.routing;
  if (!routing) return null;
  const name = skills.find((s) => s.id === routing.chosen)?.name ?? routing.chosen;
  switch (routing.method) {
    case "explicit":
      return `Skill: ${name} (chosen by you)`;
    case "single-candidate":
      return `Skill: ${name} (the only skill that applies right now)`;
    case "model":
      return routing.chosen
        ? `Skill: ${name} (chosen by the model${routing.confidence != null ? `, ${Math.round(routing.confidence * 100)}% confident` : ""})`
        : "No skill fits this request (decided by the model)";
    default:
      return "No skill applies yet";
  }
}

const useStyles = makeStyles({
  root: { display: "grid", gap: tokens.spacingVerticalL },
  row: { display: "flex", gap: tokens.spacingHorizontalS, alignItems: "center", flexWrap: "wrap" },
  group: { display: "grid", gap: tokens.spacingVerticalS },
  proposal: {
    display: "grid",
    gridTemplateColumns: "minmax(0, 1fr) auto",
    gap: tokens.spacingHorizontalM,
    alignItems: "start",
    padding: tokens.spacingVerticalS,
    borderRadius: tokens.borderRadiusMedium,
    border: `${tokens.strokeWidthThin} solid ${tokens.colorNeutralStroke2}`,
    "@media (max-width: 720px)": { gridTemplateColumns: "1fr" },
  },
  flagged: { border: `${tokens.strokeWidthThick} solid ${tokens.colorPaletteRedBorder2}` },
  label: { color: tokens.colorNeutralForeground3 },
  detail: { color: tokens.colorNeutralForeground2 },
  list: { margin: 0, paddingLeft: tokens.spacingHorizontalL },
});

interface Props {
  projectId: string;
  /** The current specification, when known: a remote model needs its classification. */
  revision?: SpecRevision;
  etag: string;
  onApplied: (next: { revision: SpecRevision; etag: string }) => void;
  /** Poll interval while a run is in progress. */
  pollMs?: number;
  /** Debounce before screening the typed request. */
  scanDelayMs?: number;
}

function newKey(): string {
  return `discovery-${crypto.randomUUID()}`;
}

function isActive(run: Run | null): boolean {
  return run !== null && (run.status === "queued" || run.status === "running");
}

function isWorkflowOpen(workflow: Workflow | null): boolean {
  return workflow !== null && workflow.status !== "completed" && workflow.status !== "cancelled";
}

export function DiscoveryTab({ projectId, revision, etag, onApplied, pollMs = 1500, scanDelayMs = 400 }: Props) {
  const styles = useStyles();
  const { canEdit } = usePermissions();
  const [status, setStatus] = useState<AiStatus | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [message, setMessage] = useState("");
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [skillId, setSkillId] = useState<string>(AUTO);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<unknown>(null);
  const [idempotencyKey, setIdempotencyKey] = useState(newKey);
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [asPipeline, setAsPipeline] = useState(false);
  const draftScan = useInjectionScan(message, scanDelayMs);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoadError(null);
      try {
        const [ai, runs, skillList, workflows] = await Promise.all([
          api.aiStatus(signal),
          api.listRuns(projectId, signal),
          api.listSkills(projectId, signal),
          api.listWorkflows(projectId, signal),
        ]);
        setStatus(ai);
        setRun(runs.items[0] ?? null);
        setSkills(skillList.items);
        setWorkflow(workflows.items[0] ?? null);
      } catch (error) {
        if (!signal?.aborted) setLoadError(error);
      }
    },
    [projectId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  // Poll while the latest run is in progress; resumes automatically after a page refresh.
  const activeRunId = isActive(run) ? run?.id : undefined;
  useEffect(() => {
    if (!activeRunId) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      api.getRun(projectId, activeRunId, controller.signal).then(
        (next) => setRun(next),
        () => undefined, // transient polling errors are retried on the next tick
      );
    }, pollMs);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [activeRunId, projectId, pollMs]);

  // While a workflow is running, follow it: when one step finishes without needing review,
  // the server starts the next step, and the newest step run replaces the one shown.
  const runningWorkflowId = workflow?.status === "running" ? workflow.id : undefined;
  useEffect(() => {
    if (!runningWorkflowId) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      api.getWorkflow(projectId, runningWorkflowId, controller.signal).then(
        (next) => {
          setWorkflow(next);
          const latest = next.steps[next.current_step]?.run_ids.at(-1) ?? next.steps.at(-1)?.run_ids.at(-1);
          if (latest) {
            api.getRun(projectId, latest, controller.signal).then(
              (latestRun) => setRun(latestRun),
              () => undefined,
            );
          }
        },
        () => undefined, // retried on the next tick
      );
    }, pollMs);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [runningWorkflowId, projectId, pollMs]);

  const refreshSkills = useCallback(() => {
    api.listSkills(projectId).then(
      (list) => setSkills(list.items),
      () => undefined, // applicability refreshes again on the next load
    );
  }, [projectId]);

  const start = async () => {
    setStarting(true);
    setStartError(null);
    try {
      if (asPipeline) {
        const started = await api.startWorkflow(projectId, PIPELINE_ID, message.trim(), idempotencyKey);
        setWorkflow(started);
        const first = started.steps[0]?.run_ids.at(-1);
        if (first) setRun(await api.getRun(projectId, first));
      } else {
        const created = await api.startRun(projectId, message.trim(), skillId || null, idempotencyKey);
        setRun(created);
      }
      setIdempotencyKey(newKey());
    } catch (error) {
      setStartError(error);
    } finally {
      setStarting(false);
    }
  };

  if (loadError !== null) return <ProblemMessage error={loadError} onRetry={() => void load()} />;
  if (status === null) return <Spinner label="Loading discovery" />;

  if (!status.configured) {
    return (
      <MessageBar intent="info" layout="multiline">
        <MessageBarBody>
          <MessageBarTitle>No AI model is configured</MessageBarTitle>
          Discovery proposes requirements with an AI model. An administrator can configure Qwen through Hugging Face, a
          self-hosted model, or gpt-oss on Ollama by setting <code>MODEL_PROFILE</code> and <code>MODEL_ID</code> on the
          API server. You can still edit the specification directly.
        </MessageBarBody>
      </MessageBar>
    );
  }

  const trimmed = message.trim();
  const tooLong = message.length > MAX_CHARS;
  const selected = skills.find((s) => s.id === skillId);
  const busy = starting || isActive(run) || workflow?.status === "running";
  const showWorkflow = workflow !== null && (isWorkflowOpen(workflow) || run?.workflow_id === workflow.id);

  return (
    <div className={styles.root}>
      <div className={styles.row}>
        <Caption1>
          Model: <strong>{status.model}</strong>
        </Caption1>
        {status.remote ? (
          <Badge appearance="tint" color="warning">
            Remote provider: descriptions leave your network
          </Badge>
        ) : (
          <Badge appearance="tint" color="success">
            Local model
          </Badge>
        )}
      </div>
      {status.circuit === "open" && (
        <MessageBar intent="warning">
          <MessageBarBody>
            The model provider kept failing, so new runs fail fast for a short cooldown instead of waiting for timeouts.
            Try again in a minute.
          </MessageBarBody>
        </MessageBar>
      )}

      {status.remote && revision && !revision.spec.security?.classification?.value && (
        <ClassifyProject projectId={projectId} revision={revision} etag={etag} onSaved={onApplied} />
      )}

      <Field
        label="Skill"
        hint={selected ? selected.description : "The workspace picks the skill that fits your request."}
      >
        <Select value={skillId} disabled={asPipeline} onChange={(_, data) => setSkillId(data.value)}>
          <option value={AUTO}>Let the workspace choose</option>
          {skills.map((s) => (
            <option key={s.id} value={s.id} disabled={!s.applicable}>
              {s.applicable
                ? s.name
                : `${s.name} (needs ${s.unmet_preconditions.map((p) => PRECONDITION_LABELS[p] ?? p).join(", ")})`}
            </option>
          ))}
        </Select>
      </Field>

      <Field
        label="What do you need?"
        hint="Describe the application, or ask for something specific such as acceptance criteria or a conflict check. Proposals are only added after you review them."
        validationState={tooLong ? "error" : "none"}
        validationMessage={tooLong ? `Use at most ${MAX_CHARS} characters.` : undefined}
      >
        <Textarea
          value={message}
          resize="vertical"
          rows={5}
          onChange={(_, data) => setMessage(data.value)}
          placeholder="For example: finance operations need to configure adjustments, validate source files, simulate calculations and send risky transactions for approval."
        />
      </Field>
      {draftScan && draftScan.risk !== "none" && <InjectionWarning scan={draftScan} phase="draft" />}
      <Switch
        checked={asPipeline}
        onChange={(_, data) => setAsPipeline(data.checked)}
        label="Run as a pipeline: discovery, then acceptance criteria, then a conflict check, pausing for your review after each step"
      />
      <div className={styles.row}>
        <Button appearance="primary" onClick={start} disabled={busy || !trimmed || tooLong || !canEdit}>
          {starting ? "Starting…" : "Run"}
        </Button>
      </div>
      {!canEdit && <Caption1>Your role in this project is viewer, so you cannot start AI runs.</Caption1>}
      {startError !== null && <ProblemMessage error={startError} />}

      {showWorkflow && workflow && (
        <WorkflowProgress
          projectId={projectId}
          workflow={workflow}
          onChanged={(next) => {
            setWorkflow(next);
            void load();
          }}
        />
      )}

      {run !== null && (
        <RunView
          key={run.id}
          projectId={projectId}
          run={run}
          skills={skills}
          etag={etag}
          onApplied={(result, nextEtag) => {
            setRun(result.run);
            onApplied({ revision: result.revision, etag: nextEtag });
            refreshSkills();
            // A workflow step was decided: the server started the next step; show it.
            if (result.run.workflow_id) void load();
          }}
          onRetry={(text) => setMessage(text)}
          onReload={() => void load()}
        />
      )}
    </div>
  );
}

interface RunViewProps {
  projectId: string;
  run: Run;
  skills: SkillInfo[];
  etag: string;
  onApplied: (result: ApplyRunResult, etag: string) => void;
  onRetry: (message: string) => void;
  onReload: () => void;
}

function RunView({ projectId, run, skills, etag, onApplied, onRetry, onReload }: RunViewProps) {
  const styles = useStyles();
  const { canEdit } = usePermissions();
  const views = useMemo(() => run.proposals.map(viewProposal), [run.proposals]);
  // Only explicit choices are stored; every proposal without one is "accept". One function
  // serves both the radio buttons and the apply request, so what is shown is what is sent.
  // (Initialising state from the proposals broke when a run started queued and its proposals
  // arrived later: the UI showed "Accept" but sent "reject". Found by the E2E suite.)
  const [decisions, setDecisions] = useState<Record<string, DecisionValue>>({});
  // Proposals that repeat text from a flagged part of the request start as "reject".
  const flagged = useMemo(
    () => new Map((run.safety?.flagged_proposals ?? []).map((f) => [f.proposal_id, f.phrase])),
    [run.safety],
  );
  const decisionFor = (id: string): DecisionValue => decisions[id] ?? (flagged.has(id) ? "reject" : "accept");
  const specSignals = run.safety?.spec_signals ?? [];
  const warning = (
    <>
      {run.safety && run.safety.risk !== "none" && <InjectionWarning scan={run.safety} phase="run" />}
      {specSignals.length > 0 && (
        <MessageBar intent="warning" layout="multiline">
          <MessageBarBody>
            <MessageBarTitle>The specification contains text that looks like instructions to the AI</MessageBarTitle>
            Every AI run reads the specification, so check these places. Proposals that repeat the text start as Reject.
            <ul className={styles.list} aria-label="Flagged specification text">
              {specSignals.map((s) => (
                <li key={`${s.path}:${s.kind}`}>
                  <code>{s.path}</code>: <q>{s.excerpt}</q>
                </li>
              ))}
            </ul>
          </MessageBarBody>
        </MessageBar>
      )}
    </>
  );
  const [applying, setApplying] = useState(false);
  const [applyError, setApplyError] = useState<unknown>(null);
  const [results, setResults] = useState<ApplyRunResult["results"] | null>(null);

  const routed = routingLabel(run, skills);
  const meta = run.model
    ? `${run.model.model_id} · ${run.model.usage.total_tokens} tokens · ${(run.model.latency_ms / 1000).toFixed(1)} s${
        run.model.repaired ? " · output repaired once" : ""
      }`
    : null;

  if (run.status === "queued" || run.status === "running") {
    return (
      <>
        {warning}
        <Spinner label={run.status === "queued" ? "Waiting to start…" : "The model is drafting proposals…"} />
      </>
    );
  }

  if (run.status === "failed") {
    return (
      <MessageBar intent="error" layout="multiline" role="alert">
        <MessageBarBody>
          <MessageBarTitle>Discovery did not complete</MessageBarTitle>
          {run.error?.message ?? "The run failed."}
        </MessageBarBody>
        <MessageBarActions>
          <Button onClick={() => onRetry(run.message)}>Use this request again</Button>
        </MessageBarActions>
      </MessageBar>
    );
  }

  if (run.redacted) {
    return (
      <MessageBar intent="info">
        <MessageBarBody>This run&apos;s request and proposals were erased by your retention policy.</MessageBarBody>
      </MessageBar>
    );
  }

  if (run.not_applicable_reason) {
    return (
      <MessageBar intent="info" layout="multiline">
        <MessageBarBody>
          <MessageBarTitle>No proposals</MessageBarTitle>
          {run.not_applicable_reason}
          {routed && <div className={styles.detail}>{routed}</div>}
        </MessageBarBody>
      </MessageBar>
    );
  }

  if (run.proposals.length === 0 && !run.decisions && !results) {
    return (
      <MessageBar intent="info" layout="multiline" role="status">
        <MessageBarBody>
          <MessageBarTitle>Nothing to review</MessageBarTitle>
          {run.summary ?? "The run finished without proposals."}
          {routed && <div className={styles.detail}>{routed}</div>}
        </MessageBarBody>
      </MessageBar>
    );
  }

  if (run.decisions || results) {
    const counts = new Map<string, number>();
    for (const r of results ?? []) counts.set(r.outcome, (counts.get(r.outcome) ?? 0) + 1);
    return (
      <MessageBar intent="success" layout="multiline" role="status">
        <MessageBarBody>
          <MessageBarTitle>
            {run.applied_revision ? `Applied to revision r${run.applied_revision}` : "Decisions recorded"}
          </MessageBarTitle>
          {results ? (
            <ul className={styles.list} aria-label="Outcome per proposal">
              {[...counts.entries()].map(([outcome, count]) => (
                <li key={outcome}>
                  {OUTCOME_LABELS[outcome] ?? outcome}: {count}
                </li>
              ))}
            </ul>
          ) : (
            "Start a new run to propose further changes."
          )}
        </MessageBarBody>
      </MessageBar>
    );
  }

  const setAll = (value: DecisionValue) => setDecisions(Object.fromEntries(views.map((v) => [v.id, value])));

  const apply = async () => {
    setApplying(true);
    setApplyError(null);
    try {
      const { result, etag: nextEtag } = await api.applyRun(
        projectId,
        run.id,
        { decisions: views.map((v) => ({ proposal_id: v.id, decision: decisionFor(v.id) })) },
        etag,
      );
      setResults(result.results);
      onApplied(result, nextEtag);
    } catch (error) {
      setApplyError(error);
    } finally {
      setApplying(false);
    }
  };

  const grouped = GROUP_ORDER.map((group) => [group, views.filter((v) => v.group === group)] as const).filter(
    ([, items]) => items.length > 0,
  );
  const conflict = applyError instanceof ApiError && applyError.code === "revision-conflict";

  return (
    <section className={styles.root} aria-label="Proposals">
      <div>
        <Subtitle2 as="h2">{run.summary}</Subtitle2>
        <div>
          <Caption1>
            From “{run.message.slice(0, 120)}
            {run.message.length > 120 ? "…" : ""}” · {formatDateTime(run.created_at)}
          </Caption1>
        </div>
        {routed && (
          <div>
            <Caption1>{routed}</Caption1>
          </div>
        )}
        {run.routing?.method === "model" && run.routing.rationale && (
          <div>
            <Caption1 className={styles.detail}>Why: {run.routing.rationale}</Caption1>
          </div>
        )}
        {meta && <Caption1>{meta}</Caption1>}
      </div>
      {warning}
      <Body1>
        <strong>Accept</strong> adds a proposal as <em>proposed</em>. <strong>Confirm</strong> records it as confirmed
        by you. Confirmed facts are never overwritten by later AI runs.
      </Body1>
      <div className={styles.row}>
        <Button size="small" onClick={() => setAll("accept")}>
          Accept all
        </Button>
        <Button size="small" onClick={() => setAll("reject")}>
          Reject all
        </Button>
      </div>
      {grouped.map(([group, items]) => (
        <div key={group} className={styles.group}>
          <Subtitle2 as="h3">{GROUP_LABELS[group]}</Subtitle2>
          {items.map((v) => (
            <ProposalRow
              key={v.id}
              view={v}
              flaggedPhrase={flagged.get(v.id)}
              value={decisionFor(v.id)}
              onChange={(value) => setDecisions((prev) => ({ ...prev, [v.id]: value }))}
            />
          ))}
        </div>
      ))}
      {conflict ? (
        <MessageBar intent="warning" role="alert">
          <MessageBarBody>
            <MessageBarTitle>The specification changed</MessageBarTitle>
            Someone saved a newer revision. Reload, then apply your decisions again.
          </MessageBarBody>
          <MessageBarActions>
            <Button onClick={onReload}>Reload</Button>
          </MessageBarActions>
        </MessageBar>
      ) : (
        applyError !== null && <ProblemMessage error={applyError} />
      )}
      <div className={styles.row}>
        <Button appearance="primary" onClick={apply} disabled={applying || !canEdit}>
          {applying ? "Applying…" : "Apply decisions"}
        </Button>
      </div>
    </section>
  );
}

function ProposalRow({
  view,
  flaggedPhrase,
  value,
  onChange,
}: {
  view: ProposalView;
  flaggedPhrase?: string;
  value: DecisionValue;
  onChange: (value: DecisionValue) => void;
}) {
  const styles = useStyles();
  const { canConfirm } = usePermissions();
  return (
    <div className={mergeClasses(styles.proposal, flaggedPhrase !== undefined && styles.flagged)}>
      <div>
        <Caption1 className={styles.label}>{view.label}</Caption1>
        <Body1 as="p" style={{ margin: 0 }}>
          {view.text}{" "}
          {view.badges.map((b) => (
            <Badge key={b} appearance="outline" size="small">
              {b}
            </Badge>
          ))}
        </Body1>
        {view.detail && <Caption1 className={styles.detail}>{view.detail}</Caption1>}
        {flaggedPhrase !== undefined && (
          <div>
            <Badge appearance="tint" color="danger" size="small">
              Repeats flagged text: “{flaggedPhrase}”
            </Badge>
          </div>
        )}
      </div>
      <RadioGroup
        layout="horizontal"
        value={value}
        aria-label={`Decision for ${view.label.toLowerCase()}: ${view.text}`}
        onChange={(_, data) => onChange(data.value as DecisionValue)}
      >
        <Radio value="accept" label="Accept" />
        <Radio value="confirm" label="Confirm" disabled={!canConfirm} />
        <Radio value="reject" label="Reject" />
      </RadioGroup>
    </div>
  );
}
