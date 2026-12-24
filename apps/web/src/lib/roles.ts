import type { Schemas } from "./api/client";

export const canEdit = (role: Schemas["Role"] | undefined) => role === "owner" || role === "admin" || role === "editor";
export const canAdmin = (role: Schemas["Role"] | undefined) => role === "owner" || role === "admin";
