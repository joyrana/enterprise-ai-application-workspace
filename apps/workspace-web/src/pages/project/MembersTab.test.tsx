import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { mockFetch, problem } from "../../test/fetchMock";
import { project, specRevision } from "../../test/fixtures";
import { renderAt } from "../../test/render";

const SPEC = `/api/v1/projects/${project.id}/spec`;
const MEMBERS = `/api/v1/projects/${project.id}/members`;
const member = (user_id: string, role: string) => ({
  user_id,
  role,
  added_by: "alice",
  added_at: "2026-12-24T10:00:00Z",
});

describe("MembersTab", () => {
  it("lets an admin add a member and shows why a removal is refused", async () => {
    const { calls } = mockFetch([
      { method: "GET", path: SPEC, body: specRevision() },
      { method: "GET", path: MEMBERS, body: { items: [member("alice", "admin")] } },
      { method: "PUT", path: `${MEMBERS}/bob`, body: { items: [member("alice", "admin"), member("bob", "editor")] } },
      {
        method: "DELETE",
        path: `${MEMBERS}/alice`,
        status: 409,
        body: problem(409, "last-project-admin", "A project needs at least one admin"),
      },
    ]);
    renderAt(`/projects/${project.id}/members`);
    await userEvent.type(await screen.findByRole("textbox", { name: "User id" }), "bob");
    await userEvent.click(screen.getByRole("button", { name: "Add member" }));
    expect(await screen.findByRole("combobox", { name: "Role of bob" })).toHaveValue("editor");
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ role: "editor" });
    await userEvent.click(screen.getByRole("button", { name: "Remove alice" }));
    expect(await screen.findByText("A project needs at least one admin")).toBeInTheDocument();
  });

  it("shows a viewer the project without actions they cannot take", async () => {
    mockFetch([
      { method: "GET", path: SPEC, body: { ...specRevision(), my_role: "viewer" } },
      { method: "GET", path: MEMBERS, body: { items: [member("alice", "admin")] } },
    ]);
    renderAt(`/projects/${project.id}/members`);
    expect(await screen.findByText("alice")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add member" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Specification" }));
    expect(screen.queryByRole("button", { name: "Save revision" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "JSON" }));
    expect(screen.getByRole("textbox", { name: "Specification (JSON)" })).toHaveAttribute("readonly");
  });

  it("deletes the project only after its name is typed", async () => {
    const { calls } = mockFetch([
      { method: "GET", path: SPEC, body: specRevision() },
      { method: "GET", path: MEMBERS, body: { items: [member("alice", "admin")] } },
      { method: "DELETE", path: `/api/v1/projects/${project.id}` },
      { method: "GET", path: "/api/v1/projects", body: { items: [], next_cursor: null } },
    ]);
    renderAt(`/projects/${project.id}/members`);
    await userEvent.click(await screen.findByRole("button", { name: "Delete project…" }));
    const confirm = screen.getByRole("button", { name: "Delete project" });
    expect(confirm).toBeDisabled();
    await userEvent.type(screen.getByRole("textbox", { name: /Type the project/ }), "Finance ops");
    await userEvent.click(confirm);
    expect(await screen.findByText(/No projects yet/)).toBeInTheDocument();
    expect(calls.find((c) => c.method === "DELETE")?.url).toContain("confirm_name=Finance+ops");
  });
});
