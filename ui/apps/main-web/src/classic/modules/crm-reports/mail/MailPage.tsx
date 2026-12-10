import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ChevronDown,
  ChevronUp,
  Folder,
  Forward,
  Inbox,
  Paperclip,
  Reply,
  ReplyAll,
  Send,
  Trash2,
} from "lucide-react";
import { useEffect, useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { saveDownload, sizeLabel } from "../../../../features/chat/api";
import { readBase64 } from "../../../../features/documents/api";
import {
  addressList,
  addressText,
  deleteMail,
  fetchFolders,
  fetchMail,
  fetchMailFile,
  fetchMailMessage,
  fetchMyMailboxes,
  folderOrder,
  forwardMail,
  MAIL_FILES_LIMIT,
  markMail,
  moveMail,
  replyMail,
  sendMail,
  type MailFile,
  type MailFolder,
  type MailMessage,
  type Mailbox,
} from "../../../../features/mail/api";
import { ApiError, messageOf } from "../../../../lib/api";
import {
  Dialog,
  FileUpload,
  FormGrid,
  LoadState,
  SelectField,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  useConfirm,
} from "../../../components";
import { dateTimeText } from "../shared";

/**
 * The old Mail page: "Compose Mail" and each mailbox with its folders on the left, the
 * folder's mails in the middle, the open mail on the right.
 *
 * Mail is read and sent through the organization's Microsoft 365 mailboxes
 * (`/messaging/mailboxes`): the shared mailboxes the person is a member of and their own.
 * When Microsoft 365 is not connected the page shows the API's "not set up" answer.
 */

const FOLDER_ICON: Record<string, typeof Inbox> = {
  inbox: Inbox,
  sentitems: Send,
  deleteditems: Trash2,
  archive: Archive,
};

const PAGE = 50;

const initials = (text: string) =>
  text
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join("");

type Compose =
  | { mode: "new" }
  | { mode: "reply" | "replyAll" | "forward"; message: MailMessage };

async function readMailFiles(files: File[]): Promise<MailFile[]> {
  const total = files.reduce((sum, file) => sum + file.size, 0);
  if (total > MAIL_FILES_LIMIT)
    throw new ApiError(400, "file_refused", "Attachments together may be up to 3 MB.");
  return Promise.all(
    files.map(async (file) => ({
      name: file.name,
      content_type: file.type || "application/octet-stream",
      data: await readBase64(file),
    })),
  );
}

function quoted(message: MailMessage): string {
  return `\n\n----- Original message -----\nFrom: ${addressText([message.sender])}\nSent: ${dateTimeText(message.received_at)}\nSubject: ${message.subject}\n\n${message.body}`;
}

function ComposeDialog({
  mailboxes,
  mailboxId,
  compose,
  onClose,
  onSent,
}: {
  mailboxes: Mailbox[];
  mailboxId: string;
  compose: Compose;
  onClose: () => void;
  onSent: () => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const source = compose.mode === "new" ? null : compose.message;
  const replying = compose.mode === "reply" || compose.mode === "replyAll";
  const [from, setFrom] = useState(mailboxId || mailboxes[0]?.id || "");
  const [to, setTo] = useState(replying && source ? source.sender.address : "");
  const [cc, setCc] = useState(
    compose.mode === "replyAll" && source ? source.cc.map((p) => p.address).join("; ") : "",
  );
  const [bcc, setBcc] = useState("");
  const [subject, setSubject] = useState(
    source
      ? `${compose.mode === "forward" ? "Fw" : "Re"}: ${source.subject.replace(/^(re|fw|fwd):\s*/i, "")}`
      : "",
  );
  const [body, setBody] = useState(source && compose.mode === "forward" ? quoted(source) : "");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const title = { new: "New Mail", reply: "Reply", replyAll: "Reply All", forward: "Forward" }[
    compose.mode
  ];
  const ready =
    Boolean(from) &&
    (replying
      ? Boolean(body.trim() || files.length)
      : addressList(to).length > 0 &&
        (compose.mode === "forward" || Boolean(subject.trim() || body.trim())));

  const send = async () => {
    setBusy(true);
    setError("");
    try {
      const attachments = await readMailFiles(files);
      if (compose.mode === "new") {
        await sendMail(tenant.id, from, {
          to: addressList(to),
          cc: addressList(cc),
          bcc: addressList(bcc),
          subject,
          body,
          attachments,
        });
      } else if (compose.mode === "forward") {
        await forwardMail(tenant.id, from, {
          message_id: compose.message.id,
          to: addressList(to),
          body,
          attachments,
        });
      } else {
        await replyMail(tenant.id, from, {
          message_id: compose.message.id,
          body,
          everyone: compose.mode === "replyAll",
          attachments,
        });
      }
      toast.success("Mail sent.");
      onSent();
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={title}
      width={760}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={!ready || busy}
            onClick={() => void send()}
          >
            Send
          </button>
        </>
      }
    >
      {error ? (
        <p className="cc-field-error" role="alert">
          {error}
        </p>
      ) : null}
      <FormGrid>
        <SelectField
          label="From"
          value={from}
          disabled={source !== null}
          onChange={(event) => setFrom(event.target.value)}
          options={mailboxes.map((m) => ({
            value: m.id,
            label: m.display_name ? `${m.display_name} <${m.address}>` : m.address,
          }))}
        />
        <TextField
          label="To"
          required={!replying}
          value={to}
          disabled={replying}
          hint="Separate addresses with ; or ,"
          onChange={(event) => setTo(event.target.value)}
        />
        <TextField
          label="Cc"
          value={cc}
          disabled={compose.mode !== "new"}
          onChange={(event) => setCc(event.target.value)}
        />
        <TextField
          label="Bcc"
          value={bcc}
          disabled={compose.mode !== "new"}
          onChange={(event) => setBcc(event.target.value)}
        />
        <TextField
          label="Subject"
          value={subject}
          disabled={compose.mode !== "new"}
          onChange={(event) => setSubject(event.target.value)}
        />
      </FormGrid>
      <TextArea
        label="Message"
        rows={8}
        value={body}
        onChange={(event) => setBody(event.target.value)}
      />
      <FileUpload onFiles={setFiles} maxMb={3} label="Attach files (up to 3 MB together)" />
    </Dialog>
  );
}

function MailView({
  mailbox,
  messageId,
  folders,
  onCompose,
  onGone,
  onRead,
}: {
  mailbox: Mailbox;
  messageId: string;
  folders: MailFolder[];
  onCompose: (compose: Compose) => void;
  onGone: () => void;
  onRead: () => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const loaded = useQuery({
    queryKey: ["classic", "crm-reports", "mail", tenant.id, mailbox.id, "message", messageId],
    retry: false,
    queryFn: () => fetchMailMessage(tenant.id, mailbox.id, messageId),
  });
  useEffect(() => {
    // Opening a message marks it read; the folder counts follow.
    if (loaded.data) onRead();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded.data?.id]);

  const act = async (work: () => Promise<unknown>, done: string, after: () => void) => {
    setBusy(true);
    try {
      await work();
      toast.success(done);
      after();
    } catch (failure) {
      toast.error(messageOf(failure));
    } finally {
      setBusy(false);
    }
  };

  const icon = (label: string, Icon: typeof Reply, onClick: () => void, danger = false) => (
    <button
      type="button"
      className="cc-icon-button"
      title={label}
      aria-label={label}
      disabled={busy}
      onClick={onClick}
      style={danger ? { color: "var(--cc-error)" } : undefined}
    >
      <Icon size={18} aria-hidden />
    </button>
  );

  return (
    <LoadState loading={loaded.isPending} error={loaded.error} onRetry={() => void loaded.refetch()}>
      {loaded.data ? (
        <article aria-label="Mail">
          <div className="cr-mail-subject">{loaded.data.subject || "(no subject)"}</div>
          <div className="cr-mail-head">
            <span className="cr-mail-avatar" aria-hidden>
              {initials(loaded.data.sender.name || loaded.data.sender.address)}
            </span>
            <div>
              <div>
                <b>{addressText([loaded.data.sender])}</b>
              </div>
              <div>To: {addressText(loaded.data.to) || "-"}</div>
              {loaded.data.cc.length ? <div>Cc: {addressText(loaded.data.cc)}</div> : null}
              {loaded.data.bcc.length ? <div>Bcc: {addressText(loaded.data.bcc)}</div> : null}
            </div>
            <div className="cr-mail-head-actions">
              <span>
                {icon("Reply", Reply, () => onCompose({ mode: "reply", message: loaded.data }))}
                {icon("Reply All", ReplyAll, () =>
                  onCompose({ mode: "replyAll", message: loaded.data }),
                )}
                {icon("Forward", Forward, () =>
                  onCompose({ mode: "forward", message: loaded.data }),
                )}
                {icon(
                  "Delete",
                  Trash2,
                  () =>
                    void (async () => {
                      const yes = await confirm({
                        message:
                          "Delete this mail? It goes to Deleted Items, where it can be brought back.",
                        confirmLabel: "Delete",
                        danger: true,
                      });
                      if (yes)
                        await act(
                          () => deleteMail(tenant.id, mailbox.id, loaded.data.id),
                          "Moved to Deleted Items.",
                          onGone,
                        );
                    })(),
                  true,
                )}
              </span>
              <span>
                <strong>Date:</strong> {dateTimeText(loaded.data.received_at)}
              </span>
              <span>
                <select
                  aria-label="Move to folder"
                  value=""
                  disabled={busy}
                  onChange={(event) => {
                    const target = folders.find((f) => f.id === event.target.value);
                    if (target)
                      void act(
                        () => moveMail(tenant.id, mailbox.id, loaded.data.id, target.id),
                        `Moved to ${target.name}.`,
                        onGone,
                      );
                  }}
                >
                  <option value="">Move to...</option>
                  {folders
                    .filter((f) => f.id !== loaded.data.folder_id)
                    .map((f) => (
                      <option key={f.id} value={f.id}>
                        {f.name}
                      </option>
                    ))}
                </select>{" "}
                <button
                  type="button"
                  className="cc-btn cc-btn-stroked"
                  disabled={busy}
                  onClick={() =>
                    void act(
                      () => markMail(tenant.id, mailbox.id, loaded.data.id, false),
                      "Marked unread.",
                      onGone,
                    )
                  }
                >
                  Mark unread
                </button>
              </span>
            </div>
          </div>
          {loaded.data.attachments.length ? (
            <ul className="cr-mail-files" aria-label="Attachments">
              {loaded.data.attachments.map((file) => (
                <li key={file.id}>
                  <Paperclip size={14} aria-hidden />{" "}
                  <button
                    type="button"
                    className="cr-link"
                    disabled={busy}
                    onClick={() =>
                      void act(
                        async () =>
                          saveDownload(
                            await fetchMailFile(tenant.id, mailbox.id, loaded.data.id, file.id),
                          ),
                        `Downloaded ${file.name}.`,
                        () => undefined,
                      )
                    }
                  >
                    {file.name}
                  </button>{" "}
                  <span className="cr-mail-item-time">{sizeLabel(file.size)}</span>
                </li>
              ))}
            </ul>
          ) : null}
          <div className="cr-mail-body">{loaded.data.body}</div>
        </article>
      ) : null}
    </LoadState>
  );
}

/** One mailbox in the left column: its name, and its folders when open. */
function MailboxFolders({
  mailbox,
  open,
  onToggle,
  chosen,
  onChoose,
  searching,
}: {
  mailbox: Mailbox;
  open: boolean;
  onToggle: () => void;
  chosen: string;
  onChoose: (folder: MailFolder, folders: MailFolder[]) => void;
  searching: boolean;
}) {
  const { tenant } = useWorkspace();
  const folders = useQuery({
    queryKey: ["classic", "crm-reports", "mail", tenant.id, mailbox.id, "folders"],
    retry: false,
    enabled: open,
    queryFn: () => fetchFolders(tenant.id, mailbox.id),
  });
  const ordered = folderOrder(folders.data ?? []);
  useEffect(() => {
    // The first open mailbox starts on its Inbox.
    if (open && !chosen && ordered.length) onChoose(ordered[0]!, ordered);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, chosen, ordered.length]);
  return (
    <>
      <button type="button" className="cr-mail-account" aria-expanded={open} onClick={onToggle}>
        {open ? <ChevronDown size={14} aria-hidden /> : <ChevronUp size={14} aria-hidden />}
        <span>{mailbox.display_name || mailbox.address}</span>
      </button>
      {open ? (
        <LoadState loading={folders.isPending} error={folders.error} onRetry={() => void folders.refetch()}>
          {ordered.map((folder) => {
            const Icon = FOLDER_ICON[folder.well_known] ?? Folder;
            return (
              <button
                key={folder.id}
                type="button"
                className="cr-mail-folder"
                aria-current={chosen === folder.id && !searching}
                onClick={() => onChoose(folder, ordered)}
              >
                <Icon size={16} aria-hidden />
                <span>{folder.name}</span>
                {folder.unread ? <span className="cr-mail-unread">{folder.unread}</span> : null}
              </button>
            );
          })}
        </LoadState>
      ) : null}
    </>
  );
}

function MailList({
  mailbox,
  folderId,
  search,
  selected,
  onSelect,
}: {
  mailbox: Mailbox;
  folderId: string;
  search: string;
  selected: string;
  onSelect: (id: string) => void;
}) {
  const { tenant } = useWorkspace();
  const mails = useInfiniteQuery({
    queryKey: ["classic", "crm-reports", "mail", tenant.id, mailbox.id, "list", folderId, search],
    retry: false,
    initialPageParam: "",
    queryFn: ({ pageParam }) =>
      fetchMail(tenant.id, mailbox.id, {
        folder_id: folderId,
        search,
        page_token: pageParam,
        limit: PAGE,
      }),
    getNextPageParam: (last) => last.next_token || undefined,
  });
  const rows = (mails.data?.pages ?? []).flatMap((page) => page.messages);
  return (
    <LoadState loading={mails.isPending} error={mails.error} onRetry={() => void mails.refetch()}>
      {rows.length === 0 ? (
        <p className="cr-nodata">
          {search ? "No mail found." : "There are no messages in this folder."}
        </p>
      ) : null}
      {rows.map((message) => (
        <button
          key={message.id}
          type="button"
          className="cr-mail-item"
          aria-current={message.id === selected}
          onClick={() => onSelect(message.id)}
        >
          <span className="cr-mail-item-top">
            {message.read ? (
              <span>{message.sender.name || message.sender.address}</span>
            ) : (
              <b>{message.sender.name || message.sender.address}</b>
            )}
            <span className="cr-mail-item-time">{dateTimeText(message.received_at)}</span>
          </span>
          <span className="cr-mail-item-body">
            {message.has_attachments ? <Paperclip size={12} aria-label="Has attachments" /> : null}{" "}
            {message.subject || "(no subject)"}
          </span>
        </button>
      ))}
      {mails.hasNextPage ? (
        <button
          type="button"
          className="cc-btn cc-btn-stroked"
          disabled={mails.isFetchingNextPage}
          onClick={() => void mails.fetchNextPage()}
        >
          Load more
        </button>
      ) : null}
    </LoadState>
  );
}

export function MailPage() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const client = useQueryClient();
  const boxes = useQuery({
    queryKey: ["classic", "crm-reports", "mail", tenant.id, "mailboxes"],
    retry: false,
    queryFn: () => fetchMyMailboxes(tenant.id),
  });
  const usable = (boxes.data?.mailboxes ?? []).filter((m) => m.usable);
  const [openBoxes, setOpenBoxes] = useState<string[] | null>(null);
  const [place, setPlace] = useState<{ mailboxId: string; folderId: string; folders: MailFolder[] }>(
    { mailboxId: "", folderId: "", folders: [] },
  );
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState("");
  const [compose, setCompose] = useState<Compose | null>(null);
  const opened = openBoxes ?? (usable[0] ? [usable[0].id] : []);
  const mailbox = usable.find((m) => m.id === place.mailboxId);

  useEffect(() => {
    // Searching waits for a pause in typing.
    const timer = setTimeout(() => setSearch(typed.trim()), 400);
    return () => clearTimeout(timer);
  }, [typed]);

  const refresh = (mailboxId: string) =>
    void client.invalidateQueries({
      queryKey: ["classic", "crm-reports", "mail", tenant.id, mailboxId],
    });

  if (boxes.isPending || boxes.error) {
    return <LoadState loading={boxes.isPending} error={boxes.error} onRetry={() => void boxes.refetch()} />;
  }
  if (!boxes.data.connected) {
    return (
      <p className="cr-nodata" role="status">
        Mail is not set up yet. It needs the owner&apos;s Microsoft 365 mailbox access; until then
        nothing can be read or sent here.
      </p>
    );
  }
  if (!usable.length) {
    return (
      <p className="cr-nodata" role="status">
        You are not a member of any mailbox yet. An admin adds mailboxes and their members under
        Mailbox settings.
      </p>
    );
  }

  return (
    <div className="cr-mail">
      <aside className="cr-mail-side" aria-label="Mail folders">
        <div className="cr-mail-compose">
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={!access.can("messaging.mailbox.use")}
            onClick={() => setCompose({ mode: "new" })}
          >
            Compose Mail
          </button>
        </div>
        {usable.map((box) => (
          <MailboxFolders
            key={box.id}
            mailbox={box}
            open={opened.includes(box.id)}
            onToggle={() =>
              setOpenBoxes(
                opened.includes(box.id) ? opened.filter((id) => id !== box.id) : [...opened, box.id],
              )
            }
            chosen={place.mailboxId === box.id ? place.folderId : place.mailboxId ? "-" : ""}
            searching={Boolean(search)}
            onChoose={(folder, folders) => {
              setPlace({ mailboxId: box.id, folderId: folder.id, folders });
              setTyped("");
              setSearch("");
              setSelected("");
            }}
          />
        ))}
      </aside>
      <section className="cr-mail-list" aria-label="Mails">
        <div className="cr-mail-toolbar">
          <input
            type="search"
            aria-label="Search mail"
            placeholder="Search"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
          />
        </div>
        {mailbox && place.folderId ? (
          <MailList
            mailbox={mailbox}
            folderId={place.folderId}
            search={search}
            selected={selected}
            onSelect={setSelected}
          />
        ) : (
          <p className="cr-nodata">Choose a folder.</p>
        )}
      </section>
      <section className="cr-mail-detail" aria-label="Mail detail">
        {mailbox && selected ? (
          <MailView
            key={selected}
            mailbox={mailbox}
            messageId={selected}
            folders={place.folders}
            onCompose={setCompose}
            onRead={() => {
              void client.invalidateQueries({
                queryKey: ["classic", "crm-reports", "mail", tenant.id, mailbox.id, "folders"],
              });
            }}
            onGone={() => {
              setSelected("");
              refresh(mailbox.id);
            }}
          />
        ) : (
          <p className="cr-nodata">Select a mail to read it.</p>
        )}
      </section>
      {compose ? (
        <ComposeDialog
          mailboxes={usable}
          mailboxId={place.mailboxId}
          compose={compose}
          onClose={() => setCompose(null)}
          onSent={() => {
            setCompose(null);
            refresh(place.mailboxId || usable[0]!.id);
          }}
        />
      ) : null}
    </div>
  );
}
