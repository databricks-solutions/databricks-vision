/** Display helpers for the signed-in user and image owners (per-user galleries, issue #15). */

/** "jane.doe@acme.com" → "jane.doe": the short name shown in the navbar and on cards. */
export function shortName(email?: string | null): string {
  if (!email) return "";
  const at = email.indexOf("@");
  return at > 0 ? email.slice(0, at) : email;
}

/** Who made an image, for labels: "you", the owner's short name, or "Legacy" (owner unknown). */
export function ownerLabel(owner: string | null | undefined, me: string | undefined): string {
  if (!owner) return "Legacy";
  if (me && owner === me) return "you";
  return shortName(owner);
}

/** Folder names are stored lowercase with underscores; show them with spaces. */
export function folderLabel(name: string): string {
  return name.replace(/_/g, " ");
}
