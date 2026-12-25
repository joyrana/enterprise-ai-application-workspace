import {
  Accordion,
  AccordionHeader,
  AccordionItem,
  AccordionPanel,
  Badge,
  Body1,
  Button,
  Field,
  Select,
  Subtitle2,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import { useState } from "react";
import { usePermissions } from "../../../auth/projectRole";
import { ConfirmToggle } from "./ConfirmToggle";
import { FieldEditor, ObjectEditor } from "./FieldEditor";
import {
  SECTIONS,
  blank,
  isObject,
  isTracked,
  propertyOf,
  resolve,
  sectionLabel,
  titleOf,
  toIdentifier,
  type JsonObject,
  type Schema,
  type Section,
} from "./schema";

const useStyles = makeStyles({
  root: { display: "grid", gap: tokens.spacingVerticalM },
  picker: { maxWidth: "360px" },
  panel: { display: "grid", gap: tokens.spacingVerticalM, paddingBlock: tokens.spacingVerticalS },
  title: { display: "flex", gap: tokens.spacingHorizontalS, alignItems: "center", flexWrap: "wrap" },
});

interface Props {
  spec: JsonObject;
  /** The saved specification: identifiers in it are fixed, because other parts refer to them. */
  saved: JsonObject;
  onChange: (spec: JsonObject) => void;
}

/** Edits the specification section by section. Every control comes from its JSON Schema. */
export default function SpecForm({ spec, saved, onChange }: Props) {
  const styles = useStyles();
  const { canEdit, canConfirm } = usePermissions();
  const [section, setSection] = useState<Section>("metadata");
  const schema = propertyOf(section);
  const value = spec[section];
  const set = (next: (typeof spec)[string]) => onChange({ ...spec, [section]: next });
  /** Only approvers can change what is confirmed; the server checks this too. */
  const locked = (item: unknown) => !canEdit || (!canConfirm && isObject(item as never) && isConfirmed(item));

  return (
    <div className={styles.root}>
      <Field label="Section" className={styles.picker}>
        <Select value={section} onChange={(_, data) => setSection(data.value as Section)}>
          {SECTIONS.map((name) => {
            const content = spec[name];
            const count = Array.isArray(content) ? ` (${content.length})` : "";
            return (
              <option key={name} value={name}>
                {sectionLabel(name) + count}
              </option>
            );
          })}
        </Select>
      </Field>
      {schema.type === "array" ? (
        <Collection
          key={section}
          section={section}
          schema={resolve(schema.items ?? {})}
          items={(Array.isArray(value) ? value : []).filter(isObject)}
          saved={saved}
          spec={spec}
          locked={locked}
          onChange={set}
        />
      ) : (
        <FieldEditor
          key={section}
          name={section}
          schema={schema}
          value={value}
          spec={spec}
          readOnly={locked(value)}
          onChange={set}
        />
      )}
    </div>
  );
}

function isConfirmed(item: unknown): boolean {
  return isTracked(item as never) && (item as JsonObject).status === "confirmed";
}

function Collection({
  section,
  schema,
  items,
  saved,
  spec,
  locked,
  onChange,
}: {
  section: Section;
  schema: Schema;
  items: JsonObject[];
  saved: JsonObject;
  spec: JsonObject;
  locked: (item: unknown) => boolean;
  onChange: (items: JsonObject[]) => void;
}) {
  const styles = useStyles();
  const { canEdit } = usePermissions();
  const [open, setOpen] = useState<number[]>([]);
  const savedItems = (Array.isArray(saved[section]) ? saved[section] : []).filter(isObject);
  const isSaved = (item: JsonObject) => savedItems.some((s) => s.id === item.id);
  const name = sectionLabel(section).toLowerCase();

  const replace = (index: number, next: JsonObject) => {
    const old = items[index];
    // A new item's identifier follows its name until someone types another one.
    if (old && "id" in next && !isSaved(old) && next.id === old.id && old.id === freeId(old, spec, old)) {
      next = { ...next, id: freeId(next, spec, old) };
    }
    onChange(items.map((item, i) => (i === index ? next : item)));
  };

  return (
    <div className={styles.root}>
      {items.length === 0 && <Body1>There are no {name} yet.</Body1>}
      <Accordion
        multiple
        collapsible
        openItems={open}
        onToggle={(_, data) => setOpen(data.openItems as number[])}
        aria-label={sectionLabel(section)}
      >
        {items.map((item, index) => (
          <AccordionItem key={index} value={index}>
            <AccordionHeader as="h2">
              <span className={styles.title}>
                <Subtitle2>{titleOf(item)}</Subtitle2>
                {isTracked(item) && (
                  <Badge appearance="tint" color={isConfirmed(item) ? "success" : "informative"}>
                    {isConfirmed(item) ? "Confirmed" : "Proposed"}
                  </Badge>
                )}
              </span>
            </AccordionHeader>
            <AccordionPanel>
              <div className={styles.panel}>
                {canEdit && locked(item) && (
                  <Body1>This is confirmed. Only people with the approver role can change it.</Body1>
                )}
                <ObjectEditor
                  schema={schema}
                  value={item}
                  spec={spec}
                  readOnly={locked(item)}
                  skip={isSaved(item) ? "id" : undefined}
                  onChange={(next) => replace(index, next)}
                />
                {isTracked(item) && (
                  <ConfirmToggle item={item} what={titleOf(item)} onChange={(next) => replace(index, next)} />
                )}
                {!locked(item) && (
                  <div>
                    <Button
                      onClick={() => {
                        setOpen(open.filter((i) => i !== index).map((i) => (i > index ? i - 1 : i)));
                        onChange(items.filter((_, i) => i !== index));
                      }}
                    >
                      {`Remove ${titleOf(item)}`}
                    </Button>
                  </div>
                )}
              </div>
            </AccordionPanel>
          </AccordionItem>
        ))}
      </Accordion>
      {canEdit && (
        <div>
          <Button
            onClick={() => {
              const item = blank(schema);
              if ("id" in item) item.id = freeId(item, spec);
              onChange([...items, item]);
              setOpen([...open, items.length]);
            }}
          >
            {`Add to ${name}`}
          </Button>
        </div>
      )}
    </div>
  );
}

/** An identifier made from the item's name. Identifiers are unique across the whole specification. */
function freeId(item: JsonObject, spec: JsonObject, self?: JsonObject): string {
  const title = titleOf({ ...item, id: "" });
  const base = (title === "Untitled" ? "" : toIdentifier(title).slice(0, 40).replace(/-+$/, "")) || "new-item";
  const taken = new Set(
    Object.values(spec)
      .flatMap((section) => (Array.isArray(section) ? section : []))
      .filter((other) => isObject(other) && other !== self)
      .map((other) => (other as JsonObject).id),
  );
  let id = base;
  for (let n = 2; taken.has(id); n += 1) id = `${base}-${n}`;
  return id;
}
