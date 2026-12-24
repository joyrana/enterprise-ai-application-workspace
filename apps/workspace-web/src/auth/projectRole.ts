import { createContext, useContext } from "react";
import type { ProjectRole } from "../api/client";

const ORDER: ProjectRole[] = ["viewer", "editor", "approver", "admin"];

export interface Permissions {
  role: ProjectRole;
  canEdit: boolean;
  canConfirm: boolean;
  canManage: boolean;
}

/** What a project role allows (ADR-0021). The server enforces it; the UI only avoids dead ends. */
export function permissions(role: ProjectRole): Permissions {
  const rank = ORDER.indexOf(role);
  return { role, canEdit: rank >= 1, canConfirm: rank >= 2, canManage: rank >= 3 };
}

export const ProjectRoleContext = createContext<Permissions>(permissions("admin"));

export function usePermissions(): Permissions {
  return useContext(ProjectRoleContext);
}
