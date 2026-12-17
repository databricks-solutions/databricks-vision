/**
 * Sharing UI for per-user galleries.
 *
 * - SharingPanel: owner, Shared status and actions for one image. The owner can publish it to a
 *   Shared folder (existing or new), move it between Shared folders and unpublish it. Admins can
 *   unpublish anyone's image, move legacy images, and assign an owner to a legacy image (one made
 *   before ownership was recorded).
 * - PublishBatchControl: "Publish all to Shared" for a batch run's owner.
 */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Share2, UserPlus, Users } from "lucide-react";
import { toast } from "sonner";
import {
  apiErrorMessage,
  getBatchDetailKey,
  listBatchesKey,
  listFoldersKey,
  useAssignOwner,
  useListFolders,
  useMe,
  usePublishBatch,
  usePublishImage,
  useUnpublishImage,
} from "@/lib/api";
import { folderLabel, ownerLabel } from "@/lib/user";
import { Button } from "@/components/ui/button";

const NEW_FOLDER = "__new__";

function useRefreshSharing(batchId: string) {
  const queryClient = useQueryClient();
  return () => {
    queryClient.invalidateQueries({ queryKey: ["/api/gallery"] });
    queryClient.invalidateQueries({ queryKey: listFoldersKey() });
    queryClient.invalidateQueries({ queryKey: listBatchesKey() });
    queryClient.invalidateQueries({ queryKey: getBatchDetailKey({ batch_id: batchId }) });
  };
}

/** Pick an existing Shared folder or name a new one, then submit. */
function SharedFolderPicker({ initial, submitLabel, pending, onSubmit, onCancel }: {
  initial?: string | null;
  submitLabel: string;
  pending: boolean;
  onSubmit: (folder: string) => void;
  onCancel: () => void;
}) {
  const { data: foldersData } = useListFolders();
  const sharedFolders = (foldersData?.data ?? []).filter((f) => f.shared);
  const [target, setTarget] = useState(() => initial ?? sharedFolders[0]?.name ?? NEW_FOLDER);
  const [newName, setNewName] = useState("");

  return (
    <form
      className="flex flex-wrap items-center gap-1.5"
      onSubmit={(e) => {
        e.preventDefault();
        const folder = target === NEW_FOLDER ? newName.trim() : target;
        if (!folder) { toast.error("Name the Shared folder"); return; }
        onSubmit(folder);
      }}
    >
      <select
        value={target}
        onChange={(e) => setTarget(e.target.value)}
        className="h-7 rounded-md border bg-background px-1.5 text-xs"
        aria-label="Shared folder"
      >
        {sharedFolders.map((f) => (
          <option key={f.id} value={f.name}>{folderLabel(f.name)}</option>
        ))}
        <option value={NEW_FOLDER}>+ New Shared folder…</option>
      </select>
      {target === NEW_FOLDER && (
        <input
          autoFocus
          className="h-7 min-w-0 flex-1 rounded-md border bg-background px-2 text-xs"
          placeholder="Folder name"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
        />
      )}
      <Button type="submit" size="sm" className="h-7 text-xs" disabled={pending}>
        {pending ? "Publishing…" : submitLabel}
      </Button>
      <Button type="button" size="sm" variant="ghost" className="h-7 text-xs" onClick={onCancel}>
        Cancel
      </Button>
    </form>
  );
}

export interface SharingPanelImage {
  id: number;
  batch_id: string;
  owner_email?: string | null;
  shared_folder?: string | null;
  published_by?: string | null;
}

export function SharingPanel({ image }: { image: SharingPanelImage }) {
  const { data: meData } = useMe();
  const me = meData?.data;
  const refresh = useRefreshSharing(image.batch_id);

  const [choosing, setChoosing] = useState(false);
  const [assigning, setAssigning] = useState(false);
  const [ownerEmail, setOwnerEmail] = useState("");

  const publish = usePublishImage();
  const unpublish = useUnpublishImage();
  const assign = useAssignOwner();

  const owner = image.owner_email ?? null;
  const isOwner = !!me && owner === me.email;
  const isAdmin = !!me?.is_admin;
  const canPublish = isOwner || (isAdmin && owner === null);
  // A legacy image has no owner's gallery to fall back to, so it can't be unpublished.
  const canUnpublish = !!image.shared_folder && owner !== null && (isOwner || isAdmin);

  function submitPublish(folder: string) {
    publish.mutate(
      { batch_id: image.batch_id, image_id: image.id, folder },
      {
        onSuccess: ({ data }) => {
          toast.success(`Published to Shared › ${folderLabel(data.shared_folder ?? folder)}`);
          setChoosing(false);
          refresh();
        },
        onError: (err) => toast.error(apiErrorMessage(err, "Publish failed")),
      },
    );
  }

  function submitUnpublish() {
    unpublish.mutate(
      { batch_id: image.batch_id, image_id: image.id },
      {
        onSuccess: () => { toast.success("Removed from Shared"); refresh(); },
        onError: (err) => toast.error(apiErrorMessage(err, "Unpublish failed")),
      },
    );
  }

  function submitAssign() {
    if (!ownerEmail.trim()) return;
    assign.mutate(
      { batch_id: image.batch_id, email: ownerEmail.trim() },
      {
        onSuccess: ({ data }) => {
          toast.success(`Owner set to ${data.owner_email}`);
          setAssigning(false);
          setOwnerEmail("");
          refresh();
        },
        onError: (err) => toast.error(apiErrorMessage(err, "Couldn't assign the owner")),
      },
    );
  }

  return (
    <div className="rounded-md border bg-muted/30 p-2 space-y-2 text-xs">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="inline-flex items-center gap-1" title={owner ?? "Made before owners were recorded"}>
          <span className="text-muted-foreground">Owner:</span>
          <span className="font-medium">{ownerLabel(owner, me?.email)}</span>
        </span>
        <span className="inline-flex items-center gap-1">
          {image.shared_folder ? (
            <>
              <Users className="h-3 w-3 text-muted-foreground" />
              <span className="text-muted-foreground">In Shared ›</span>
              <span className="font-medium">{folderLabel(image.shared_folder)}</span>
            </>
          ) : (
            <span className="text-muted-foreground">Private to {isOwner ? "you" : "its owner"}</span>
          )}
        </span>
      </div>

      {choosing ? (
        <SharedFolderPicker
          initial={image.shared_folder}
          submitLabel="Publish"
          pending={publish.isPending}
          onSubmit={submitPublish}
          onCancel={() => setChoosing(false)}
        />
      ) : assigning ? (
        <form
          className="flex flex-wrap items-center gap-1.5"
          onSubmit={(e) => { e.preventDefault(); submitAssign(); }}
        >
          <input
            autoFocus
            type="email"
            className="h-7 min-w-0 flex-1 rounded-md border bg-background px-2 text-xs"
            placeholder="owner@company.com"
            value={ownerEmail}
            onChange={(e) => setOwnerEmail(e.target.value)}
          />
          <Button type="submit" size="sm" className="h-7 text-xs" disabled={assign.isPending}>
            {assign.isPending ? "Saving…" : "Assign"}
          </Button>
          <Button type="button" size="sm" variant="ghost" className="h-7 text-xs" onClick={() => setAssigning(false)}>
            Cancel
          </Button>
        </form>
      ) : (canPublish || canUnpublish || (isAdmin && owner === null)) && (
        <div className="flex flex-wrap gap-1.5">
          {canPublish && (
            <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => setChoosing(true)}>
              <Share2 className="h-3 w-3 mr-1" />{image.shared_folder ? "Move in Shared" : "Publish to Shared"}
            </Button>
          )}
          {canUnpublish && (
            <Button size="sm" variant="outline" className="h-7 text-xs" onClick={submitUnpublish} disabled={unpublish.isPending}>
              {unpublish.isPending ? "Removing…" : "Remove from Shared"}
            </Button>
          )}
          {isAdmin && owner === null && (
            <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => setAssigning(true)} title="Admins: give this legacy image its owner">
              <UserPlus className="h-3 w-3 mr-1" />Assign owner
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

/** "Publish all to Shared" for a batch run: every successful image not yet in Shared. */
export function PublishBatchControl({ batchId, unpublished }: { batchId: string; unpublished: number }) {
  const [choosing, setChoosing] = useState(false);
  const publish = usePublishBatch();
  const refresh = useRefreshSharing(batchId);

  if (choosing) {
    return (
      <SharedFolderPicker
        submitLabel={`Publish ${unpublished}`}
        pending={publish.isPending}
        onCancel={() => setChoosing(false)}
        onSubmit={(folder) => publish.mutate(
          { batch_id: batchId, folder },
          {
            onSuccess: ({ data }) => {
              toast.success(`Published ${data.published} image${data.published === 1 ? "" : "s"} to Shared › ${folderLabel(data.folder)}`);
              setChoosing(false);
              refresh();
            },
            onError: (err) => toast.error(apiErrorMessage(err, "Publish failed")),
          },
        )}
      />
    );
  }
  return (
    <Button
      variant="outline"
      size="sm"
      onClick={() => setChoosing(true)}
      disabled={unpublished === 0}
      title={unpublished === 0 ? "Every successful image is already in Shared" : "Publish this run's images to a Shared folder"}
    >
      <Share2 className="h-4 w-4 mr-1" />Publish all to Shared
    </Button>
  );
}
