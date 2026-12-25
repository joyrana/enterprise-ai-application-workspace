import {
  Body1,
  Button,
  Caption1,
  Field,
  Input,
  Select,
  Spinner,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import { type FormEvent, useState } from "react";
import { api, type MemberList, type ProjectRole } from "../../api/client";
import { usePermissions } from "../../auth/projectRole";
import { ProblemMessage } from "../../components/ProblemMessage";
import { formatDateTime } from "../../format";
import { useAsync } from "../../hooks/useAsync";
import { DeleteProject } from "./DeleteProject";

const ROLES: { id: ProjectRole; label: string }[] = [
  { id: "viewer", label: "Viewer: read" },
  { id: "editor", label: "Editor: edit, run AI, accept proposals, build" },
  { id: "approver", label: "Approver: also confirm" },
  { id: "admin", label: "Admin: also manage members" },
];

const useStyles = makeStyles({
  root: { display: "grid", gap: tokens.spacingVerticalM },
  form: { display: "flex", gap: tokens.spacingHorizontalS, flexWrap: "wrap", alignItems: "end" },
  scroll: { overflowX: "auto" },
});

/** Who can do what in this project (ADR-0021). */
export function MembersTab({ projectId, projectName }: { projectId: string; projectName: string }) {
  const styles = useStyles();
  const { canManage, role: myRole } = usePermissions();
  const { state, reload, setData } = useAsync<MemberList>(
    (signal) => api.listMembers(projectId, signal),
    `${projectId}:members`,
  );
  const [userId, setUserId] = useState("");
  const [role, setRole] = useState<ProjectRole>("editor");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const act = async (action: () => Promise<MemberList>) => {
    setBusy(true);
    setError(null);
    try {
      setData(await action());
      return true;
    } catch (e) {
      setError(e);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const add = async (event: FormEvent) => {
    event.preventDefault();
    if (await act(() => api.setMember(projectId, userId.trim(), role))) setUserId("");
  };

  if (state.status === "loading") return <Spinner label="Loading members" />;
  if (state.status === "error") return <ProblemMessage error={state.error} onRetry={reload} />;

  return (
    <div className={styles.root}>
      <Body1>
        Your role here is <strong>{myRole}</strong>. People who are not listed have the organization&apos;s default
        role.
      </Body1>
      {canManage && (
        <form className={styles.form} onSubmit={(e) => void add(e)}>
          <Field label="User id" hint="As your identity provider reports it.">
            <Input value={userId} maxLength={128} onChange={(_, data) => setUserId(data.value)} />
          </Field>
          <Field label="Role">
            <Select value={role} onChange={(_, data) => setRole(data.value as ProjectRole)}>
              {ROLES.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.label}
                </option>
              ))}
            </Select>
          </Field>
          <Button type="submit" appearance="primary" disabled={busy || !userId.trim()}>
            Add member
          </Button>
        </form>
      )}
      {error !== null && <ProblemMessage error={error} />}
      <div className={styles.scroll}>
        <Table aria-label="Project members">
          <TableHeader>
            <TableRow>
              <TableHeaderCell>User</TableHeaderCell>
              <TableHeaderCell>Role</TableHeaderCell>
              <TableHeaderCell>Added</TableHeaderCell>
              {canManage && <TableHeaderCell>Actions</TableHeaderCell>}
            </TableRow>
          </TableHeader>
          <TableBody>
            {state.data.items.map((m) => (
              <TableRow key={m.user_id}>
                <TableCell>{m.user_id}</TableCell>
                <TableCell>
                  {canManage ? (
                    <Select
                      aria-label={`Role of ${m.user_id}`}
                      value={m.role}
                      disabled={busy}
                      onChange={(_, data) =>
                        void act(() => api.setMember(projectId, m.user_id, data.value as ProjectRole))
                      }
                    >
                      {ROLES.map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.id}
                        </option>
                      ))}
                    </Select>
                  ) : (
                    m.role
                  )}
                </TableCell>
                <TableCell>
                  <Caption1>
                    {formatDateTime(m.added_at)} by {m.added_by}
                  </Caption1>
                </TableCell>
                {canManage && (
                  <TableCell>
                    <Button
                      size="small"
                      disabled={busy}
                      aria-label={`Remove ${m.user_id}`}
                      onClick={() => void act(() => api.removeMember(projectId, m.user_id))}
                    >
                      Remove
                    </Button>
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {canManage && (
        <div>
          <DeleteProject projectId={projectId} name={projectName} />
        </div>
      )}
    </div>
  );
}
