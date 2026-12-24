import { Badge, Body1, Caption1, Spinner, Tab, TabList, Title2, makeStyles, tokens } from "@fluentui/react-components";
import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, type SpecRevision } from "../../api/client";
import { ProjectRoleContext, permissions } from "../../auth/projectRole";
import { ProblemMessage } from "../../components/ProblemMessage";
import { RouterLink } from "../../components/RouterLink";
import { useAsync } from "../../hooks/useAsync";
import { AuditTab } from "./AuditTab";
import { CodeTab } from "./CodeTab";
import { DiscoveryTab } from "./DiscoveryTab";
import { HistoryTab } from "./HistoryTab";
import { MembersTab } from "./MembersTab";
import { OverviewTab } from "./OverviewTab";
import { ScreensTab } from "./ScreensTab";
import { SpecEditorTab, type SpecDraft } from "./SpecEditorTab";

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "discovery", label: "Discovery" },
  { id: "specification", label: "Specification" },
  { id: "screens", label: "Screens" },
  { id: "code", label: "Code" },
  { id: "history", label: "History" },
  { id: "audit", label: "Audit" },
  { id: "members", label: "Members" },
] as const;
type TabId = (typeof TABS)[number]["id"];

const useStyles = makeStyles({
  header: { display: "grid", gap: tokens.spacingVerticalXS, marginBottom: tokens.spacingVerticalM },
  titleRow: { display: "flex", alignItems: "center", gap: tokens.spacingHorizontalM, flexWrap: "wrap" },
  panel: {
    marginTop: tokens.spacingVerticalM,
    backgroundColor: tokens.colorNeutralBackground1,
    borderRadius: tokens.borderRadiusLarge,
    padding: tokens.spacingHorizontalL,
    boxShadow: tokens.shadow4,
    minWidth: 0,
  },
});

interface Current {
  revision: SpecRevision;
  etag: string;
}

export function ProjectPage() {
  const styles = useStyles();
  const navigate = useNavigate();
  const { projectId = "", tab } = useParams();
  const selected: TabId = TABS.some((t) => t.id === tab) ? (tab as TabId) : "overview";
  const { state, reload, setData } = useAsync<Current>((signal) => api.getSpec(projectId, signal), projectId);
  const [historyKey, setHistoryKey] = useState(0);
  const [draft, setDraft] = useState<SpecDraft | null>(null);
  const hasDraft = draft !== null;

  useEffect(() => setDraft(null), [projectId]);

  // The browser asks before closing or reloading the page while there are unsaved edits.
  useEffect(() => {
    if (!hasDraft) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [hasDraft]);

  const onSaved = useCallback(
    (next: Current) => {
      setData(next);
      setHistoryKey((k) => k + 1);
    },
    [setData],
  );

  if (state.status === "loading") return <Spinner label="Loading project" />;
  if (state.status === "error") {
    return (
      <>
        <ProblemMessage error={state.error} onRetry={reload} />
        <p>
          <RouterLink to="/projects">Back to projects</RouterLink>
        </p>
      </>
    );
  }

  const { revision, etag } = state.data;
  const spec = revision.spec;

  return (
    <ProjectRoleContext.Provider value={permissions(revision.my_role)}>
      <div className={styles.header}>
        <RouterLink to="/projects">Projects</RouterLink>
        <div className={styles.titleRow}>
          <Title2 as="h1">{spec.metadata.name}</Title2>
          <Badge appearance="outline" aria-label={`Revision ${revision.revision}`}>
            r{revision.revision}
          </Badge>
        </div>
        {spec.metadata.description && <Body1>{spec.metadata.description}</Body1>}
        <Caption1>Specification schema {revision.schema_version}</Caption1>
      </div>
      <TabList
        selectedValue={selected}
        onTabSelect={(_, data) => navigate(`/projects/${projectId}/${String(data.value)}`)}
        aria-label="Project sections"
      >
        {TABS.map((t) => (
          <Tab key={t.id} value={t.id}>
            {t.label}
          </Tab>
        ))}
      </TabList>
      <section className={styles.panel} aria-label={TABS.find((t) => t.id === selected)?.label}>
        {selected === "overview" && <OverviewTab revision={revision} />}
        {selected === "discovery" && (
          <DiscoveryTab projectId={projectId} revision={revision} etag={etag} onApplied={onSaved} />
        )}
        {selected === "specification" && (
          <SpecEditorTab
            key={etag}
            projectId={projectId}
            revision={revision}
            etag={etag}
            onSaved={onSaved}
            onReload={() => {
              setDraft(null);
              reload();
            }}
            draft={draft}
            onDraftChange={setDraft}
          />
        )}
        {selected === "screens" && <ScreensTab projectId={projectId} revision={revision.revision} />}
        {selected === "code" && <CodeTab projectId={projectId} revision={revision.revision} />}
        {selected === "history" && <HistoryTab key={historyKey} projectId={projectId} />}
        {selected === "members" && <MembersTab projectId={projectId} projectName={spec.metadata.name} />}
        {selected === "audit" && <AuditTab key={historyKey} projectId={projectId} />}
      </section>
    </ProjectRoleContext.Provider>
  );
}
