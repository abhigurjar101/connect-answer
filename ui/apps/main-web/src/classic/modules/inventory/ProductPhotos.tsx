import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Star, Trash2 } from "lucide-react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { addPhoto, fetchPhotos, fetchPhotoUrl, fileBase64, removePhoto, setMainPhoto, type Item, type Photo } from "../../../features/inventory/api";
import { FileUpload, LoadState, useClassicAccess } from "../../components";
import { useRunner } from "./parts";

/** The old Product page's Photos section: upload PNG or JPEG photos, choose the main one,
 *  remove one (switched off, not deleted). Photos are kept by `documents`. */

const PHOTO_TYPES = ["image/png", "image/jpeg"];

function PhotoTile({ item, photo, canChange, onChanged }: { item: Item; photo: Photo; canChange: boolean; onChanged: () => void }) {
  const { tenant } = useWorkspace();
  const { busy, run } = useRunner();
  const url = useQuery({
    queryKey: ["classic-inventory", tenant.id, "photo", item.id, photo.document_id],
    staleTime: 10 * 60_000,
    retry: false,
    queryFn: () => fetchPhotoUrl(tenant.id, item.id, photo.document_id),
  });
  return (
    <figure className="inv-photo">
      {url.data ? <img src={url.data} alt={photo.title || item.name} /> : <span className="inv-muted">{url.isError ? "Not shown" : "Loading…"}</span>}
      <figcaption>
        {photo.main ? <strong>Main</strong> : <span>{photo.title}</span>}
        {canChange ? (
          <span>
            {photo.main ? null : (
              <button
                type="button"
                className="inv-icon-btn"
                aria-label={`Make main ${photo.title}`}
                title="Make Main"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    await setMainPhoto(tenant.id, item.id, photo.document_id);
                    onChanged();
                  }, "Main photo changed successfully.")
                }
              >
                <Star size={15} />
              </button>
            )}
            <button
              type="button"
              className="inv-icon-btn inv-danger"
              aria-label={`Delete photo ${photo.title}`}
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await removePhoto(tenant.id, item.id, photo.document_id);
                  onChanged();
                }, "Photo deleted successfully.")
              }
            >
              <Trash2 size={15} />
            </button>
          </span>
        ) : null}
      </figcaption>
    </figure>
  );
}

export function ProductPhotos({ item }: { item: Item }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const client = useQueryClient();
  const { busy, run } = useRunner();
  const key = ["classic-inventory", tenant.id, "photos", item.id];
  const photos = useQuery({ queryKey: key, retry: false, queryFn: () => fetchPhotos(tenant.id, item.id) });
  const canChange = access.canWrite("inventory.settings.change");
  const refresh = () => void client.invalidateQueries({ queryKey: key });
  const upload = (files: File[]) =>
    void run(async () => {
      for (const file of files) {
        if (!PHOTO_TYPES.includes(file.type)) throw new Error(`${file.name} is not a PNG or JPEG photo.`);
        await addPhoto(tenant.id, item.id, { content_type: file.type, data: await fileBase64(file), title: file.name });
      }
      refresh();
    }, "Photo uploaded successfully.");
  return (
    <>
      {canChange ? <FileUpload accept={PHOTO_TYPES.join(",")} maxMb={8} disabled={busy} onFiles={upload} label="Drop PNG or JPEG photos here or click to browse" /> : null}
      <LoadState loading={photos.isPending} error={photos.error} onRetry={() => void photos.refetch()}>
        {photos.data?.length ? (
          <div className="inv-photos">
            {photos.data.map((photo) => (
              <PhotoTile key={photo.document_id} item={item} photo={photo} canChange={canChange} onChanged={refresh} />
            ))}
          </div>
        ) : (
          <p className="inv-note">No Photos Found</p>
        )}
      </LoadState>
    </>
  );
}
