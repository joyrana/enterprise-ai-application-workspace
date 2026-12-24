import { Badge, Checkbox } from "@fluentui/react-components";
import { usePermissions } from "../../../auth/projectRole";
import { withConfirmation, type JsonObject } from "./schema";

/** Shows whether something is confirmed, and lets approvers confirm it. */
export function ConfirmToggle({
  item,
  what,
  onChange,
}: {
  item: JsonObject;
  what: string;
  onChange: (item: JsonObject) => void;
}) {
  const { canConfirm } = usePermissions();
  if (item.status === "unknown") return null;
  const confirmed = item.status === "confirmed";
  if (!canConfirm) {
    return (
      <Badge appearance="tint" color={confirmed ? "success" : "informative"}>
        {confirmed ? "Confirmed" : "Proposed"}
      </Badge>
    );
  }
  return (
    <Checkbox
      label={`Confirmed: ${what}`}
      checked={confirmed}
      onChange={(_, data) => onChange(withConfirmation(item, data.checked === true))}
    />
  );
}
