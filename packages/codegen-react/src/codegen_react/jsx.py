"""Print a render tree as TSX. Data never becomes code.

* Every string from the spec is emitted as a JSON string literal inside braces
  (``{"..."}``) with ``ensure_ascii``: quotes, backslashes, braces, ``*/``,
  line separators and non-ASCII characters cannot end the literal.
* Component names and prop names must be on an allowlist (the same one the
  workspace preview uses); anything else is a :class:`GenerationError`, not
  output.
* Prop values are type-checked (string, int, bool) and enumerated values are
  checked against their allowed sets.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from design_system import RenderNode
from design_system.ir import Form as IrForm
from design_system.ir import FormField as IrField
from design_system.ir import Table as IrTable


class GenerationError(Exception):
    pass


def literal(value: str) -> str:
    """A TypeScript string literal for arbitrary text."""
    return json.dumps(value, ensure_ascii=True)


Check = Callable[[object], bool]


def _str(v: object) -> bool:
    return isinstance(v, str) and len(v) <= 2000


def _bool(v: object) -> bool:
    return isinstance(v, bool)


def _small_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 < v < 100


def _length(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100_000


def _route(v: object) -> bool:
    return isinstance(v, str) and re.fullmatch(r"/[a-z0-9/-]{0,199}", v) is not None


def _short(v: object) -> bool:
    return isinstance(v, str) and 0 < len(v) <= 200


def _decimal(v: object) -> bool:
    return isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v) is not None


def _one_of(*values: str) -> Check:
    return lambda v: isinstance(v, str) and v in values


_TYPO: dict[str, Check] = {"as": _one_of("h1", "h2", "h3", "h4", "p", "span")}

#: component -> allowed props. Mirrors apps/workspace-web/src/design/RenderTree.tsx (tested for equality).
ALLOWED: dict[str, dict[str, Check]] = {
    "Title1": _TYPO,
    "Title2": _TYPO,
    "Title3": _TYPO,
    "Subtitle1": _TYPO,
    "Subtitle2": _TYPO,
    "Body1": _TYPO,
    "Body1Strong": _TYPO,
    "Caption1": _TYPO,
    "Field": {"label": _str, "required": _bool, "hint": _str},
    "Input": {
        "name": _str,
        "type": _one_of("text", "number", "date", "datetime-local"),
        "required": _bool,
        "min": _short,
        "max": _short,
        "minLength": _length,
        "maxLength": _length,
        "pattern": _short,
        "step": _one_of("any"),
    },
    "Textarea": {"name": _str, "required": _bool, "minLength": _length, "maxLength": _length},
    "Select": {"name": _str, "required": _bool},
    "Checkbox": {"label": _str, "name": _str, "required": _bool},
    "Button": {
        "appearance": _one_of("primary", "secondary"),
        "type": _one_of("button", "submit"),
        "navigateTo": _route,
    },
    "Table": {"aria-label": _str},
    "TableHeader": {},
    "TableRow": {},
    "TableHeaderCell": {},
    "TableBody": {},
    "TableCell": {"colSpan": _small_int},
    "Card": {"aria-label": _str},
    "MessageBar": {"intent": _one_of("info", "warning", "error", "success")},
    "MessageBarBody": {},
    "MessageBarTitle": {},
    "Toolbar": {"aria-label": _str},
    "ToolbarButton": {"appearance": _one_of("primary", "subtle"), "navigateTo": _route},
    "form": {"aria-label": _str},
    "section": {"aria-label": _str},
    "div": {"data-unsupported": _str, "data-role": _one_of("actions")},
    "span": {},
    "option": {"value": _str, "disabled": _bool},
    "input": {"type": _one_of("file"), "name": _str},
}

_PROP_NAME = re.compile(r"^[a-zA-Z][a-zA-Z0-9-]*$")


def is_library_component(name: str) -> bool:
    return name[:1].isupper()


#: Props that become behaviour in generated code rather than attributes.
_BEHAVIOUR_PROPS = {"navigateTo"}


def _props(node: RenderNode) -> str:
    allowed = ALLOWED.get(node.component)
    if allowed is None:
        raise GenerationError(f"component '{node.component}' is not allowed")
    parts: list[str] = []
    for key in sorted(node.props):
        value = node.props[key]
        check = allowed.get(key)
        if check is None or not _PROP_NAME.fullmatch(key):
            raise GenerationError(f"prop '{key}' is not allowed on {node.component}")
        if not check(value):
            raise GenerationError(f"invalid value for {node.component}.{key}")
        if key in _BEHAVIOUR_PROPS:
            continue
        if isinstance(value, bool):
            parts.append(key if value else f"{key}={{false}}")
        elif isinstance(value, int):
            parts.append(f"{key}={{{value}}}")
        else:
            parts.append(f"{key}={{{literal(value)}}}")
    return "".join(f" {p}" for p in parts)


def _classes(node: RenderNode) -> str:
    if node.component == "form":
        return " className={layout.form}"
    if node.component == "div" and node.props.get("data-role") == "actions":
        return " className={layout.actions}"
    if node.component == "div" and "data-unsupported" in node.props:
        return " className={layout.unsupported}"
    if node.component == "section":
        return " className={layout.section}"
    return ""


def _control_name(field: RenderNode) -> str | None:
    for child in field.children:
        name = child.props.get("name")
        if isinstance(name, str):
            return name
    return None


@dataclass
class DataBindings:
    """What the printer needs to bind tables, forms and reference fields to entity stores."""

    #: IR node id -> IR node (tables, forms, fields), to find entity bindings for render nodes.
    ir_nodes: dict[str, object] = field(default_factory=dict)
    #: Entities that have a generated store.
    entities: set[str] = field(default_factory=set)
    #: (entity id, field name) -> referenced entity id.
    references: dict[tuple[str, str], str] = field(default_factory=dict)
    #: entity id -> route of its list screen, where a bound form returns after saving.
    list_routes: dict[str, str] = field(default_factory=dict)
    #: Route of the screen being printed (a form never "returns" to its own screen).
    current_route: str = ""
    #: screen id -> route, for row actions that open another screen.
    screen_routes: dict[str, str] = field(default_factory=dict)
    #: (entity id, field name) -> kind of value.
    kinds: dict[tuple[str, str], str] = field(default_factory=dict)


class Printer:
    """Prints one screen's render tree; records which hooks and components the output needs."""

    def __init__(self, bindings: DataBindings | None = None) -> None:
        self.bindings = bindings or DataBindings()
        #: module -> names the screen imports from the app's own files.
        self.local: dict[str, set[str]] = {}
        #: Permission checks the screen uses ("can", "canOpen").
        self.access: set[str] = set()
        self.form_args: dict[str, str] = {}
        self.bound_forms: set[str] = set()
        self.data_hooks: list[str] = []
        #: bound form variable -> (entity id, editing variable)
        self.form_entities: dict[str, tuple[str, str]] = {}
        self.uses_search_params = False
        self.forms: list[str] = []
        #: form variable -> field name -> label, for the error summary.
        self.labels: dict[str, dict[str, str]] = {}
        self.uses_navigate = False
        self.extra_components: set[str] = set()

    def need(self, module: str, *names: str) -> None:
        self.local.setdefault(module, set()).update(names)

    def _defaults(self, node: RenderNode, form_var: str | None) -> str:
        """Initial values when a bound form edits an existing record."""
        if form_var not in self.form_entities:
            return ""
        entity, editing = self.form_entities[str(form_var)]
        name = node.props.get("name")
        if not isinstance(name, str):
            return ""
        value = f"fieldValue({literal(entity)}, {editing}.record, {literal(name)})"
        if node.component in ("Input", "Textarea", "Select"):
            self.need("../data/entities", "fieldValue")
            return f" defaultValue={{{value}}}"
        if node.component == "Checkbox":
            self.need("../data/entities", "fieldValue")
            return f' defaultChecked={{{value} === "true"}}'
        return ""

    def _behaviour(self, node: RenderNode, form_var: str | None) -> str:
        out = self._defaults(node, form_var)
        target = node.props.get("navigateTo")
        if isinstance(target, str):
            self.uses_navigate = True
            out += f" onClick={{() => navigate({literal(target)})}}"
        if node.component == "form":
            var = f"form{len(self.forms) + 1}"
            self.forms.append(var)
            self.need("../forms", "useFormState")
            out += f" noValidate onSubmit={{{var}.onSubmit}}"
            self._bind_form(node, var)
        if node.component == "Checkbox" and form_var is not None:
            name, label = node.props.get("name"), node.props.get("label")
            if isinstance(name, str) and isinstance(label, str):
                self.labels.setdefault(form_var, {})[name] = label
        if node.component == "Field" and form_var is not None:
            name = _control_name(node)
            label = node.props.get("label")
            if name is not None and isinstance(label, str):
                self.labels.setdefault(form_var, {})[name] = label
            if name is not None:
                key = f"{form_var}.errors[{literal(name)}]"
                out += f' validationMessage={{{key}}} validationState={{{key} ? "error" : "none"}}'
        return out

    def _ir(self, node: RenderNode) -> object | None:
        return self.bindings.ir_nodes.get(node.ir_id) if node.ir_id else None

    def _bind_form(self, node: RenderNode, var: str) -> None:
        ir = self._ir(node)
        if not isinstance(ir, IrForm) or ir.entity_id not in self.bindings.entities:
            return
        entity = literal(ir.entity_id)
        self.bound_forms.add(var)
        self.need("../data/entities", "saveRecord")
        self.need("../forms", "formValues")
        self.need("../components/Records", "RecordForm", "useRecord")
        self.uses_search_params = True
        editing = f"editing{len(self.form_entities) + 1}"
        self.form_entities[var] = (ir.entity_id, editing)
        self.data_hooks.append(f'const {editing} = useRecord({entity}, searchParams.get("id"));')
        names = ", ".join(literal(f.name) for f in ir.fields)
        save = f"await saveRecord({entity}, formValues(form, [{names}]), {editing}.record);"
        route = self.bindings.list_routes.get(ir.entity_id)
        if route and route != self.bindings.current_route:
            self.uses_navigate = True
            save += f" navigate({literal(route)});"
        self.form_args[var] = f"{{ save: async (form) => {{ {save} }} }}"

    def _cell(self, entity: str, column: str) -> str:
        """The content of a table cell for one field."""
        ref = self.bindings.references.get((entity, column))
        if ref in self.bindings.entities:
            self.need("../components/Records", "ReferenceName")
            self.need("../data/entities", "referenceId")
            return f"<ReferenceName entity={{{literal(str(ref))}}} id={{referenceId(row, {literal(column)})}} />"
        if self.bindings.kinds.get((entity, column)) == "file":
            self.need("../components/Records", "FileLink")
            self.need("../data/entities", "fileValue")
            return f"<FileLink file={{fileValue(row, {literal(column)})}} />"
        self.need("../data/entities", "display")
        return f"{{display({literal(entity)}, row, {literal(column)})}}"

    def _row_actions(self, ir: IrTable, pad: str) -> list[str]:
        assert ir.entity_id is not None
        entity = literal(ir.entity_id)
        out: list[str] = []
        for action in ir.row_actions:
            if action.action == "edit-record" and action.target_screen in self.bindings.screen_routes:
                self.uses_navigate = True
                self.access.add("can")
                self.extra_components.add("Button")
                self.need("../data/entities", "displayName")
                target = literal(self.bindings.screen_routes[action.target_screen] + "?id=")
                out += [
                    f'{pad}{{can({entity}, "update") && (',
                    f"{pad}  <Button",
                    f'{pad}    size="small"',
                    f"{pad}    aria-label={{{literal(action.label + ' ')} + displayName({entity}, row)}}",
                    f"{pad}    onClick={{() => navigate({target} + encodeURIComponent(row.id))}}",
                    f"{pad}  >",
                    f"{pad}    {{{literal(action.label)}}}",
                    f"{pad}  </Button>",
                    f"{pad})}}",
                ]
            elif action.action == "delete-record":
                self.access.add("can")
                self.need("../components/ConfirmDelete", "ConfirmDelete")
                self.need("../data/entities", "displayName", "deleteRecord")
                out += [
                    f'{pad}{{can({entity}, "delete") && (',
                    f"{pad}  <ConfirmDelete name={{displayName({entity}, row)}} "
                    f"onConfirm={{() => deleteRecord({entity}, row)}} />",
                    f"{pad})}}",
                ]
        return out

    def _bound_table(self, node: RenderNode, ir: IrTable, pad: str, attrs: str) -> list[str]:
        assert ir.entity_id is not None
        header, body = node.children[0], node.children[1]
        header_row = header.children[0]
        empty_cell = body.children[0].children[0]
        row_c, cell_c = body.children[0].component, empty_cell.component
        rows = f"rows{len(self.data_hooks) + 1}"
        self.data_hooks.append(f"const {rows} = useRecords({literal(ir.entity_id)});")
        self.need("../components/Records", "useRecords", "SearchRecords", "Pages")
        label = literal(ir.caption)
        p = pad + "  "
        lines = [
            f"{pad}<SearchRecords records={{{rows}}} label={{{label}}} />",
            f"{pad}<{node.component}{attrs}>",
            f"{p}<{header.component}>",
            f"{p}  <{header_row.component}>",
        ]
        for i, cell in enumerate(header_row.children):
            column = ir.columns[i] if i < len(ir.columns) else None
            kind = self.bindings.kinds.get((ir.entity_id, column.key)) if column else None
            sort = (
                f" {{...{rows}.sortable({literal(column.key)})}}"
                if column and kind not in (None, "file", "reference")
                else ""
            )
            lines.append(f"{p}    <{cell.component}{sort}>{{{literal(cell.text or '')}}}</{cell.component}>")
        actions = self._row_actions(ir, p + "          ")
        empty = f"{rows}.message({literal(empty_cell.text or '')})"
        lines += [
            f"{p}  </{header_row.component}>",
            f"{p}</{header.component}>",
            f"{p}<{body.component}>",
            f"{p}  {{{rows}.items.length === 0 ? (",
            f"{p}    <{row_c}>",
            f"{p}      <{cell_c}{_props(empty_cell)}>{{{empty}}}</{cell_c}>",
            f"{p}    </{row_c}>",
            f"{p}  ) : (",
            f"{p}    {rows}.items.map((row) => (",
            f"{p}      <{row_c} key={{row.id}}>",
            *[f"{p}        <{cell_c}>{self._cell(ir.entity_id, c.key)}</{cell_c}>" for c in ir.columns],
            *([f"{p}        <{cell_c}>", *actions, f"{p}        </{cell_c}>"] if ir.row_actions else []),
            f"{p}      </{row_c}>",
            f"{p}    ))",
            f"{p}  )}}",
            f"{p}</{body.component}>",
            f"{pad}</{node.component}>",
            f"{pad}<Pages records={{{rows}}} label={{{label}}} />",
        ]
        return lines

    def _special_field(
        self, node: RenderNode, ir: IrField, pad: str, attrs: str, form_var: str | None
    ) -> list[str] | None:
        """Fields that need more than a plain control: references, files and money."""
        control = node.children[0]
        name = f" name={{{literal(ir.name)}}}"
        required = " required" if ir.required or any(v.kind == "required" for v in ir.validation) else ""
        if ir.options_from_entity in self.bindings.entities:
            ref = literal(str(ir.options_from_entity))
            inner = f"<ReferenceSelect entity={{{ref}}}{name}{required}{self._defaults(control, form_var)} />"
            self.need("../components/Inputs", "ReferenceSelect")
        elif ir.input == "file":
            current = ""
            if form_var in self.form_entities:
                editing = self.form_entities[str(form_var)][1]
                self.need("../data/entities", "fileValue")
                current = f" current={{fileValue({editing}.record, {literal(ir.name)})}}"
            inner = f"{{(fieldProps) => <FileField {{...fieldProps}}{name}{required}{current} />}}"
            self.need("../components/Inputs", "FileField")
        elif ir.number_kind == "money":
            limits = "".join(
                f" {v}={{{literal(str(control.props[v]))}}}" for v in ("min", "max") if _decimal(control.props.get(v))
            )
            inner = f"<MoneyInput{name}{required}{limits}{self._defaults(control, form_var)} />"
            self.need("../components/Inputs", "MoneyInput")
        else:
            return None
        return [f"{pad}<{node.component}{attrs}>", f"{pad}  {inner}", f"{pad}</{node.component}>"]

    def declarations(self) -> list[str]:
        out = ["const navigate = useNavigate();"] if self.uses_navigate else []
        if self.access:
            self.need("../components/Access", "useAccess")
            out.append(f"const {{ {', '.join(sorted(self.access))} }} = useAccess();")
        if self.uses_search_params:
            out.append("const [searchParams] = useSearchParams();")
        out += self.data_hooks
        out += [f"const {var} = useFormState({self.form_args.get(var, '')});" for var in self.forms]
        return out

    def _form_feedback(self, var: str, pad: str) -> list[str]:
        self.extra_components |= {"MessageBar", "MessageBarBody", "MessageBarTitle"}
        save_error = (
            [
                f"{pad}{{{var}.saveError && (",
                f'{pad}  <MessageBar intent="error">',
                f"{pad}    <MessageBarBody>",
                f"{pad}      <MessageBarTitle>Could not save</MessageBarTitle>",
                f"{pad}      {{{var}.saveError}}",
                f"{pad}    </MessageBarBody>",
                f"{pad}  </MessageBar>",
                f"{pad})}}",
            ]
            if var in self.bound_forms
            else []
        )
        return [
            *save_error,
            f"{pad}{{Object.keys({var}.errors).length > 0 && (",
            f'{pad}  <MessageBar intent="error">',
            f"{pad}    <MessageBarBody>",
            f"{pad}      <MessageBarTitle>{{`Fix ${{Object.keys({var}.errors).length}} field(s)`}}</MessageBarTitle>",
            f"{pad}      {{Object.keys({var}.errors)",
            f"{pad}        .map((name) => {var.upper()}_LABELS[name] ?? name)",
            f'{pad}        .join(", ")}}',
            f"{pad}    </MessageBarBody>",
            f"{pad}  </MessageBar>",
            f"{pad})}}",
            f"{pad}{{{var}.submitted && (",
            f'{pad}  <MessageBar intent="success">',
            f"{pad}    <MessageBarBody>",
            *(
                [
                    f"{pad}      <MessageBarTitle>Saved</MessageBarTitle>",
                    f"{pad}      The record was saved.",
                ]
                if var in self.bound_forms
                else [
                    f"{pad}      <MessageBarTitle>Validated</MessageBarTitle>",
                    f"{pad}      Saving is not connected to a backend yet.",
                ]
            ),
            f"{pad}    </MessageBarBody>",
            f"{pad}  </MessageBar>",
            f"{pad})}}",
        ]

    def label_constants(self) -> list[str]:
        out: list[str] = []
        for var in self.forms:
            entries = ", ".join(f"{literal(k)}: {literal(v)}" for k, v in sorted(self.labels.get(var, {}).items()))
            out.append(f"const {var.upper()}_LABELS: Record<string, string> = {{ {entries} }};")
        return out

    def nodes(self, nodes: list[RenderNode], indent: int, depth: int = 0, form_var: str | None = None) -> list[str]:
        if depth > 24:
            raise GenerationError("render tree is too deep")
        pad = "  " * indent
        lines: list[str] = []
        for node in nodes:
            tag = node.component
            attrs = _props(node) + _classes(node) + self._behaviour(node, form_var)
            inner_form = self.forms[-1] if tag == "form" else form_var
            ir = self._ir(node)
            if (
                tag == "Table"
                and isinstance(ir, IrTable)
                and ir.entity_id in self.bindings.entities
                and len(node.children) == 2
            ):
                lines.extend(self._bound_table(node, ir, pad, attrs))
                continue
            if tag == "Field" and isinstance(ir, IrField) and len(node.children) == 1:
                special = self._special_field(node, ir, pad, attrs, form_var)
                if special is not None:
                    lines.extend(special)
                    continue
            route = node.props.get("navigateTo")
            if isinstance(route, str) and node.text is not None:
                self.access.add("canOpen")
                lines += [
                    f"{pad}{{canOpen({literal(route)}) && (",
                    f"{pad}  <{tag}{attrs}>{{{literal(node.text)}}}</{tag}>",
                    f"{pad})}}",
                ]
                continue
            only = node.children[0] if len(node.children) == 1 else None
            if tag == "Field" and only is not None and only.component == "input":
                lines.append(f"{pad}<Field{attrs}>")
                lines.append(f"{pad}  {{(fieldProps) => <input {{...fieldProps}}{_props(only)} />}}")
                lines.append(f"{pad}</Field>")
                continue
            if node.text is None and not node.children and tag != "form":
                lines.append(f"{pad}<{tag}{attrs} />")
                continue
            if node.text is not None and not node.children:
                lines.append(f"{pad}<{tag}{attrs}>{{{literal(node.text)}}}</{tag}>")
                continue
            bound = self.form_entities.get(inner_form or "") if tag == "form" else None
            start = len(lines)
            if bound is not None:
                entity, editing = bound
                lines += [
                    f"{pad}<RecordForm entity={{{literal(entity)}}} editing={{{editing}}}>",
                    f"{pad}<{tag}{attrs} key={{`${{{editing}.key}}/${{{inner_form}.saves}}`}}>",
                ]
            else:
                lines.append(f"{pad}<{tag}{attrs}>")
            if node.text is not None:
                lines.append(f"{pad}  {{{literal(node.text)}}}")
            lines.extend(self.nodes(node.children, indent + 1, depth + 1, inner_form))
            if tag == "form" and inner_form is not None:
                lines.extend(self._form_feedback(inner_form, pad + "  "))
            lines.append(f"{pad}</{tag}>")
            if bound is not None:
                lines[start + 1 :] = [f"  {line}" for line in lines[start + 1 :]]
                lines.append(f"{pad}</RecordForm>")
        return lines


def print_nodes(nodes: list[RenderNode], indent: int, depth: int = 0) -> list[str]:
    return Printer().nodes(nodes, indent, depth)


def components_in(nodes: list[RenderNode]) -> set[str]:
    out: set[str] = set()
    for n in nodes:
        out.add(n.component)
        out |= components_in(n.children)
    return out


def needs_layout(nodes: list[RenderNode]) -> bool:
    """Whether printing these nodes references the shared layout classes."""
    return any(_classes(n) or needs_layout(n.children) for n in nodes)
