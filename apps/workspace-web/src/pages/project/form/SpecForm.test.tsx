import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import example from "../../../../../../packages/application-spec/examples/finance-operations.json";
import type { ProjectRole } from "../../../api/client";
import { mockFetch } from "../../../test/fetchMock";
import { project, specRevision } from "../../../test/fixtures";
import { renderAt } from "../../../test/render";
import { SECTIONS, label, schemaSections, toIdentifier } from "./schema";

const SPEC = `/api/v1/projects/${project.id}/spec`;

async function openForm(role: ProjectRole = "admin") {
  const revision = { ...specRevision(), my_role: role, spec: structuredClone(example) } as unknown as ReturnType<
    typeof specRevision
  >;
  const { calls } = mockFetch([
    { method: "GET", path: SPEC, body: revision, headers: { ETag: '"r1"' } },
    { method: "PUT", path: SPEC, body: specRevision(2), headers: { ETag: '"r2"', "X-Revision-Created": "true" } },
  ]);
  renderAt(`/projects/${project.id}/specification`);
  await screen.findByRole("combobox", { name: "Section" });
  return async () => {
    await userEvent.click(screen.getByRole("button", { name: "Save revision" }));
    const body = calls.find((c) => c.method === "PUT")?.body as { spec: typeof example } | undefined;
    if (!body) throw new Error("nothing was saved");
    return body.spec as unknown as Record<string, Record<string, unknown>[]>;
  };
}

const section = (name: string) => userEvent.selectOptions(screen.getByRole("combobox", { name: "Section" }), name);

describe("SpecForm", () => {
  it("has a place for every section of the specification", () => {
    expect([...SECTIONS].sort()).toEqual(schemaSections().sort());
  });

  it("keeps identifiers unique across sections", async () => {
    const save = await openForm();
    await section("roles");
    await userEvent.click(screen.getByRole("button", { name: "Add to roles" }));
    await userEvent.type(screen.getByRole("textbox", { name: /^Name/ }), "Adjustment");
    expect((await save()).roles?.at(-1)).toMatchObject({ id: "adjustment-2" }); // the entity has "adjustment"
  });

  it("names fields the way people do", () => {
    expect(label("reference_entity_id")).toBe("Reference entity");
    expect(label("persona_ids")).toBe("Persona");
    expect(label("id")).toBe("Identifier");
    expect(toIdentifier("2nd Risk score!")).toBe("nd-risk-score-");
  });

  it("changes nothing just by being opened", async () => {
    await openForm();
    for (const name of SECTIONS) await section(name);
    expect(screen.getByRole("button", { name: "Save revision" })).toBeDisabled();
  });

  it("adds an access rule without anyone writing JSON", async () => {
    const save = await openForm();
    await section("authorization");
    await userEvent.click(screen.getByRole("button", { name: "Add to access rules" }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^Role/ }), "analyst");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: /^Resource/ }), "adjustment");
    await userEvent.click(screen.getByRole("checkbox", { name: "read" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "update" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Confirmed: analyst: adjustment" }));
    const spec = await save();
    expect(spec.authorization).toEqual([
      {
        id: "analyst-adjustment",
        status: "confirmed",
        confirmed_by: "whoever-saves", // replaced by the server
        provenance: { source: "user" },
        role_id: "analyst",
        resource: "adjustment",
        actions: ["read", "update"],
      },
    ]);
  });

  it("edits nested lists, and an edit has to be confirmed again", async () => {
    const save = await openForm();
    await section("personas");
    await userEvent.click(screen.getByRole("button", { name: /Operations analyst/ }));
    await userEvent.type(screen.getByRole("textbox", { name: /Description/ }), "Works on adjustments");
    await section("entities");
    await userEvent.click(screen.getByRole("button", { name: /^Transaction/ }));
    await userEvent.click(screen.getByRole("button", { name: "Add to fields" }));
    const added = screen.getByRole("group", { name: "Untitled" });
    await userEvent.type(within(added).getByRole("textbox", { name: /^Name/ }), "Due date");
    await userEvent.selectOptions(
      within(screen.getByRole("group", { name: "due-date" })).getByRole("combobox", { name: /^Type/ }),
      "date",
    );
    // Allowed values belong to one type only.
    await userEvent.selectOptions(
      within(screen.getByRole("group", { name: "due-date" })).getByRole("combobox", { name: /^Type/ }),
      "enum",
    );
    await userEvent.type(screen.getByRole("textbox", { name: /Allowed values/ }), "soon");
    await userEvent.selectOptions(
      within(screen.getByRole("group", { name: "due-date" })).getByRole("combobox", { name: /^Type/ }),
      "date",
    );
    expect(screen.queryByRole("textbox", { name: /Allowed values/ })).not.toBeInTheDocument();
    const spec = await save();
    expect(spec.personas?.[0]).toMatchObject({
      id: "ops-analyst",
      description: "Works on adjustments",
      status: "proposed",
      confirmed_by: null,
    });
    expect(spec.entities?.[1]?.fields).toEqual([
      { name: "risk-score", type: "decimal" },
      { name: "due-date", type: "date", enum_values: [] },
    ]);
  });

  it("lets editors change proposals but not what is confirmed", async () => {
    await openForm("editor");
    await section("personas");
    await userEvent.click(screen.getByRole("button", { name: /Operations analyst/ }));
    expect(screen.getByText(/Only people with the approver role/)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /^Name/ })).toHaveAttribute("readonly");
    expect(screen.queryByRole("checkbox", { name: /^Confirmed/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remove Operations analyst" })).not.toBeInTheDocument();
  });

  it("is read-only for viewers", async () => {
    await openForm("viewer");
    expect(screen.getByRole("textbox", { name: /^Name/ })).toHaveAttribute("readonly");
    await section("roles");
    expect(screen.queryByRole("button", { name: /Add to|Remove/ })).not.toBeInTheDocument();
  });

  it("goes back to the saved text when changes are discarded", async () => {
    await openForm();
    const tags = screen.getByRole("textbox", { name: /Tags/ });
    await userEvent.type(tags, "{enter}urgent");
    expect(tags).toHaveValue("finance\noperations\nurgent");
    await userEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(await screen.findByRole("textbox", { name: /Tags/ })).toHaveValue("finance\noperations");
  });
});
