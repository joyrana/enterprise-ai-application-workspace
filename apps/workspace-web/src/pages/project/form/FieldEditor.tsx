import {
  Button,
  Caption1,
  Checkbox,
  Field,
  Input,
  Select,
  Textarea,
  makeStyles,
  tokens,
} from "@fluentui/react-components";
import {
  BOOKKEEPING,
  applies,
  blank,
  choicesFor,
  edited,
  editedFact,
  isFact,
  isObject,
  label,
  resolve,
  titleOf,
  toIdentifier,
  withProperty,
  type Json,
  type JsonObject,
  type Schema,
} from "./schema";
import { ConfirmToggle } from "./ConfirmToggle";

const useStyles = makeStyles({
  stack: { display: "grid", gap: tokens.spacingVerticalM },
  group: {
    display: "grid",
    gap: tokens.spacingVerticalS,
    margin: 0,
    padding: tokens.spacingHorizontalM,
    border: `${tokens.strokeWidthThin} solid ${tokens.colorNeutralStroke2}`,
    borderRadius: tokens.borderRadiusMedium,
  },
  choices: { display: "flex", flexWrap: "wrap" },
});

interface EditorProps {
  name: string;
  schema: Schema;
  value: Json | undefined;
  /** The whole specification, for fields that refer to other parts of it. */
  spec: JsonObject;
  required?: boolean;
  readOnly: boolean;
  onChange: (value: Json) => void;
}

/** The control for one property, chosen from its JSON Schema. */
export function FieldEditor(props: EditorProps) {
  const { name, value, spec, required, readOnly, onChange } = props;
  const schema = resolve(props.schema);
  const text = label(name);

  if (isFact(schema)) return <FactEditor {...props} schema={schema} />;
  if (schema.type === "object") {
    return (
      <ObjectEditor
        schema={schema}
        value={isObject(value) ? value : {}}
        spec={spec}
        readOnly={readOnly}
        onChange={onChange}
      />
    );
  }
  if (schema.type === "array") return <ListEditor {...props} schema={schema} />;
  if (schema.type === "boolean") {
    return (
      <Checkbox
        label={text}
        checked={value === true}
        disabled={readOnly}
        onChange={(_, data) => onChange(data.checked === true)}
      />
    );
  }

  const current = value === null || value === undefined ? "" : String(value);
  const choices = schema.enum?.map((option) => ({ value: option, text: option })) ?? choicesFor(name, spec);
  if (choices) {
    // Keep what is there even if it is no longer a choice, so that opening the form changes nothing.
    const known = current === "" || choices.some((c) => c.value === current || c.text === current);
    const selected = choices.find((c) => c.value === current || c.text === current)?.value ?? current;
    return (
      <Field label={text} required={required}>
        <Select value={selected} disabled={readOnly} onChange={(_, data) => onChange(data.value || null)}>
          {(!required || current === "") && <option value="">{required ? "Select…" : "None"}</option>}
          {!known && <option value={current}>{`${current} (not in the specification)`}</option>}
          {choices.map((c) => (
            <option key={c.value} value={c.value}>
              {c.text === c.value ? c.text : `${c.text} (${c.value})`}
            </option>
          ))}
        </Select>
      </Field>
    );
  }
  const change = (next: string) => {
    if (schema.pattern) onChange(toIdentifier(next) || (required ? "" : null));
    else onChange(next === "" && !required ? null : asValue(schema, next));
  };
  if ((schema.maxLength ?? 0) > 500) {
    return (
      <Field label={text} required={required}>
        <Textarea
          value={current}
          textarea={{ readOnly, maxLength: schema.maxLength }}
          resize="vertical"
          onChange={(_, data) => change(data.value)}
        />
      </Field>
    );
  }
  return (
    <Field label={text} required={required} hint={schema.pattern ? "Lowercase letters, digits and hyphens" : undefined}>
      <Input
        value={current}
        readOnly={readOnly}
        maxLength={schema.maxLength}
        onChange={(_, data) => change(data.value)}
      />
    </Field>
  );
}

/** A value that may be text or a number, such as the limit in a validation rule. */
function asValue(schema: Schema, text: string): Json {
  const mayBeNumber = schema.type === "number" || schema.anyOf?.some((s) => s.type === "number");
  return mayBeNumber && /^-?(0|[1-9]\d*)(\.\d*[1-9])?$/.test(text) ? Number(text) : text;
}

function FactEditor({ name, schema, value, spec, readOnly, onChange }: EditorProps) {
  const fact = isObject(value) ? value : editedFact(null);
  return (
    <div>
      <FieldEditor
        name={name}
        schema={schema.properties?.value ?? {}}
        value={fact.value}
        spec={spec}
        readOnly={readOnly}
        onChange={(next) => onChange(editedFact(next))}
      />
      <ConfirmToggle item={fact} what={label(name)} onChange={onChange} />
    </div>
  );
}

export function ObjectEditor({
  schema,
  value,
  spec,
  readOnly,
  skip,
  onChange,
}: {
  schema: Schema;
  value: JsonObject;
  spec: JsonObject;
  readOnly: boolean;
  skip?: string;
  onChange: (value: JsonObject) => void;
}) {
  const styles = useStyles();
  return (
    <div className={styles.stack}>
      {Object.entries(schema.properties ?? {})
        .filter(([name, p]) => !BOOKKEEPING.has(name) && name !== skip && resolve(p).const === undefined)
        .filter(([name]) => applies(name, value))
        // What an item is called comes first, its details after that.
        .sort(([a], [b]) => rank(a) - rank(b))
        .map(([name, property]) => (
          <FieldEditor
            key={name}
            name={name}
            schema={property}
            value={value[name] ?? property.default}
            spec={spec}
            required={schema.required?.includes(name)}
            readOnly={readOnly}
            onChange={(next) => onChange(edited(withProperty(value, name, next)))}
          />
        ))}
    </div>
  );
}

const FIRST = [
  ...["name", "title", "label", "statement", "summary", "question"],
  ...["role_id", "resource", "actions", "condition"],
  ...["type", "kind", "enum_values", "reference_entity_id", "entity_id", "required", "id", "description"],
];
function rank(name: string): number {
  const index = FIRST.indexOf(name);
  return index === -1 ? FIRST.length : index;
}

function ListEditor({ name, schema, value, spec, required, readOnly, onChange }: EditorProps) {
  const styles = useStyles();
  const item = resolve(schema.items ?? {});
  const list = Array.isArray(value) ? value : [];
  const text = label(name);

  if (item.type === "object") {
    return (
      <fieldset className={styles.group}>
        <legend>{text}</legend>
        {list.filter(isObject).map((entry, index) => (
          <fieldset key={index} className={styles.group}>
            <legend>{titleOf(entry)}</legend>
            <ObjectEditor
              schema={item}
              value={entry}
              spec={spec}
              readOnly={readOnly}
              onChange={(next) => onChange(list.map((old, i) => (i === index ? next : old)))}
            />
            {!readOnly && (
              <div>
                <Button size="small" onClick={() => onChange(list.filter((_, i) => i !== index))}>
                  {`Remove ${titleOf(entry)}`}
                </Button>
              </div>
            )}
          </fieldset>
        ))}
        {list.length === 0 && <Caption1>None yet.</Caption1>}
        {!readOnly && (
          <div>
            <Button size="small" onClick={() => onChange([...list, blank(item)])}>
              {`Add to ${text.toLowerCase()}`}
            </Button>
          </div>
        )}
      </fieldset>
    );
  }

  const choices = item.enum?.map((option) => ({ value: option, text: option })) ?? choicesFor(name, spec);
  if (choices) {
    const chosen = list.map(String);
    const all = [
      ...choices,
      ...chosen.filter((v) => !choices.some((c) => c.value === v)).map((v) => ({ value: v, text: `${v} (unknown)` })),
    ];
    return (
      <fieldset className={styles.group}>
        <legend>{`${text}${required ? " *" : ""}`}</legend>
        <div className={styles.choices}>
          {all.map((c) => (
            <Checkbox
              key={c.value}
              label={c.text}
              checked={chosen.includes(c.value)}
              disabled={readOnly}
              onChange={(_, data) =>
                onChange(data.checked === true ? [...chosen, c.value] : chosen.filter((v) => v !== c.value))
              }
            />
          ))}
          {all.length === 0 && <Caption1>There is nothing to choose from yet.</Caption1>}
        </div>
      </fieldset>
    );
  }
  return (
    <Field label={text} hint="One per line" required={required}>
      <Textarea
        defaultValue={list.map(String).join("\n")}
        textarea={{ readOnly }}
        resize="vertical"
        onChange={(_, data) =>
          onChange(
            data.value
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean),
          )
        }
      />
    </Field>
  );
}
