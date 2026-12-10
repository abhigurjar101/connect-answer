import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router";

import { useWorkspace } from "../../app/WorkspaceContext";
import { ApiError, messageOf } from "../../lib/api";
import { dateTimeText } from "../records/format";
import { useLoad, useSaver } from "../records/hooks";
import { Chip, Section, States } from "../records/kit";
import {
  endVideoVisit,
  fetchVideoVisits,
  joinVideoVisit,
  newVideoLink,
  patientJoinVideo,
  startVideoVisit,
  type SendBy,
  type VideoPass,
  type VideoStarted,
} from "./videoApi";
import "./portal.css";

/** Twilio's own browser SDK, loaded only when a real room is joined (no npm package). */
const TWILIO_VIDEO_SDK = "https://sdk.twilio.com/js/video/releases/2.28.1/twilio-video.min.js";

const SEND_BY: { value: SendBy; label: string }[] = [
  { value: "text", label: "Text it to the patient" },
  { value: "email", label: "Email it to the patient" },
  { value: "none", label: "Do not send; I will give the link myself" },
];

/**
 * Video visits with one patient, on their record and on an appointment. A person starts a
 * visit, which sends the patient a secure link for the portal; they join, and end it when
 * done. Off until Twilio Video is set up.
 */
export function VideoVisitsPanel({ contactId, appointmentId = null }: { contactId: string; appointmentId?: string | null }) {
  const { tenant } = useWorkspace();
  const saver = useSaver();
  const loaded = useLoad(() => fetchVideoVisits(tenant.id, appointmentId ? { appointment_id: appointmentId } : { contact_id: contactId }), [tenant.id, contactId, appointmentId]);
  const [sendBy, setSendBy] = useState<SendBy>("text");
  const [started, setStarted] = useState<VideoStarted | null>(null);
  const [pass, setPass] = useState<VideoPass | null>(null);
  return (
    <Section title="Video visits" description="Start a video visit and the patient gets a secure link to join from the portal. The link works until the visit ends, for one day at most.">
      <States state={loaded} what="The video visits">
        {(found) => {
          const open = found.visits.find((v) => v.status === "open");
          if (!found.available) {
            return (
              <p className="ws-notice" role="status">
                Video visits are not set up yet. They need the owner&apos;s Twilio Video account.
              </p>
            );
          }
          return (
            <div className="ws-stack">
              {pass ? <VideoRoom pass={pass} onLeave={() => setPass(null)} /> : null}
              {open ? (
                <div className="ws-stack">
                  <p>
                    <Chip tone="good">Open</Chip> Started {dateTimeText(open.created_at)}.{" "}
                    {open.joined_at ? `The patient joined ${dateTimeText(open.joined_at)}.` : "The patient has not joined yet."}
                  </p>
                  <div className="ws-actions">
                    <button
                      type="button"
                      className="button"
                      disabled={saver.busy || Boolean(pass)}
                      onClick={() => void saver.run(() => joinVideoVisit(tenant.id, open.id), "", { after: (found) => found && setPass(found) })}
                    >
                      Join
                    </button>
                    <button
                      type="button"
                      className="button button-secondary"
                      disabled={saver.busy}
                      onClick={() =>
                        void saver.run(() => newVideoLink(tenant.id, open.id, sendBy), "A new link was made.", {
                          confirm: "Make a new link? The earlier link stops working.",
                          after: (made) => {
                            if (made) setStarted(made);
                            loaded.refresh();
                          },
                        })
                      }
                    >
                      New link
                    </button>
                    <button
                      type="button"
                      className="button button-secondary"
                      disabled={saver.busy}
                      onClick={() =>
                        void saver.run(() => endVideoVisit(tenant.id, open.id), "Video visit ended.", {
                          confirm: "End this video visit? Everyone in it is disconnected and the patient's link stops working.",
                          after: () => {
                            setPass(null);
                            setStarted(null);
                            loaded.refresh();
                          },
                        })
                      }
                    >
                      End visit
                    </button>
                  </div>
                </div>
              ) : null}
              <label className="ad-tick">
                The patient&apos;s link
                <select className="ws-select" aria-label="How to send the link" value={sendBy} onChange={(event) => setSendBy(event.target.value as SendBy)}>
                  {SEND_BY.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
              {open ? null : (
                <div>
                  <button
                    type="button"
                    className="button"
                    disabled={saver.busy}
                    onClick={() =>
                      void saver.run(() => startVideoVisit(tenant.id, { contact_id: contactId, appointment_id: appointmentId, send_by: sendBy }), "Video visit started.", {
                        confirm: sendBy === "none" ? undefined : `Start a video visit and ${sendBy === "text" ? "text" : "email"} the patient a link?`,
                        after: (made) => {
                          if (made) setStarted(made);
                          loaded.refresh();
                        },
                      })
                    }
                  >
                    Start a video visit
                  </button>
                </div>
              )}
              {started ? (
                <p role="status">
                  {started.sent ? "The link was sent. " : "Nothing was sent. Give the patient this link yourself: "}
                  {started.sent ? null : <code className="vv-link">{started.link}</code>}
                </p>
              ) : null}
              {found.visits.filter((v) => v.status !== "open").length ? (
                <table className="ad-table">
                  <caption className="sr-only">Earlier video visits</caption>
                  <thead>
                    <tr>
                      <th scope="col">Started</th>
                      <th scope="col">Patient joined</th>
                      <th scope="col">Ended</th>
                    </tr>
                  </thead>
                  <tbody>
                    {found.visits
                      .filter((v) => v.status !== "open")
                      .map((v) => (
                        <tr key={v.id}>
                          <td>{dateTimeText(v.created_at)}</td>
                          <td>{v.joined_at ? dateTimeText(v.joined_at) : "No"}</td>
                          <td>{v.ended_at ? dateTimeText(v.ended_at) : ""}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              ) : null}
            </div>
          );
        }}
      </States>
    </Section>
  );
}

type TwilioTrack = { kind: string; attach: () => HTMLElement; detach: () => HTMLElement[] };
type TwilioPublication = { track: TwilioTrack | null };
type TwilioParticipant = {
  identity: string;
  tracks: Map<string, TwilioPublication>;
  on: (event: string, handler: (track: TwilioTrack) => void) => void;
};
type TwilioRoom = {
  localParticipant: TwilioParticipant;
  participants: Map<string, TwilioParticipant>;
  on: (event: string, handler: (participant: TwilioParticipant) => void) => void;
  disconnect: () => void;
};
type TwilioVideo = { connect: (token: string, options: object) => Promise<TwilioRoom> };

function loadTwilio(): Promise<TwilioVideo> {
  const ready = (window as unknown as { Twilio?: { Video?: TwilioVideo } }).Twilio?.Video;
  if (ready) return Promise.resolve(ready);
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = TWILIO_VIDEO_SDK;
    script.async = true;
    script.onload = () => {
      const video = (window as unknown as { Twilio?: { Video?: TwilioVideo } }).Twilio?.Video;
      if (video) resolve(video);
      else reject(new ApiError(503, "video_unavailable", "The video service did not load."));
    };
    script.onerror = () => reject(new ApiError(503, "video_unavailable", "The video service could not be reached."));
    document.head.appendChild(script);
  });
}

/** The room itself. On a developer's machine the pass is the local fake's: no video flows
 *  and the screen says so. */
export function VideoRoom({ pass, onLeave }: { pass: VideoPass; onLeave: () => void }) {
  const mine = useRef<HTMLDivElement | null>(null);
  const theirs = useRef<HTMLDivElement | null>(null);
  const [error, setError] = useState("");
  const [connected, setConnected] = useState(false);
  useEffect(() => {
    if (pass.simulated) return undefined;
    let room: TwilioRoom | null = null;
    let live = true;
    const show = (track: TwilioTrack, where: HTMLDivElement | null) => {
      if (where && (track.kind === "video" || track.kind === "audio")) where.appendChild(track.attach());
    };
    const join = (participant: TwilioParticipant) => {
      participant.tracks.forEach((publication) => {
        if (publication.track) show(publication.track, theirs.current);
      });
      participant.on("trackSubscribed", (track) => show(track, theirs.current));
      participant.on("trackUnsubscribed", (track) => track.detach().forEach((el) => el.remove()));
    };
    loadTwilio()
      .then((video) => video.connect(pass.token, { name: pass.room, audio: true, video: { width: 640 } }))
      .then((joined) => {
        if (!live) {
          joined.disconnect();
          return;
        }
        room = joined;
        setConnected(true);
        joined.localParticipant.tracks.forEach((publication) => {
          if (publication.track && publication.track.kind === "video") show(publication.track, mine.current);
        });
        joined.participants.forEach(join);
        joined.on("participantConnected", join);
        joined.on("disconnected", () => setConnected(false));
      })
      .catch((caught: unknown) => setError(messageOf(caught)));
    return () => {
      live = false;
      room?.disconnect();
    };
  }, [pass]);
  return (
    <div className="vv-room ad-card ad-card-pad ws-stack" aria-label="Video visit">
      {pass.simulated ? (
        <p className="ws-notice" role="status">
          Test room on this machine: Twilio Video is not connected, so no camera or sound is used. Room {pass.room}.
        </p>
      ) : (
        <>
          <div className="vv-screens">
            <div ref={theirs} className="vv-theirs" aria-label="The other people" />
            <div ref={mine} className="vv-mine" aria-label="You" />
          </div>
          {connected ? null : <p role="status">{error ? "" : "Connecting..."}</p>}
        </>
      )}
      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : null}
      <div>
        <button type="button" className="button button-secondary" onClick={onLeave}>
          Leave
        </button>
      </div>
    </div>
  );
}

/** The patient's page, opened from the link sent to them: `/p/video/{tenant}#t=...`. */
export function VideoJoin() {
  const { tenantId = "" } = useParams();
  const [token] = useState(() => new URLSearchParams(window.location.hash.replace(/^#/, "")).get("t") ?? "");
  const [pass, setPass] = useState<VideoPass | null>(null);
  const [error, setError] = useState(token ? "" : "This link is not complete. Please call the office for a new one.");
  const [busy, setBusy] = useState(false);
  const [left, setLeft] = useState(false);
  useEffect(() => {
    document.title = "Video visit | Connect Answer";
  }, []);
  const join = () => {
    setBusy(true);
    setError("");
    patientJoinVideo(tenantId, token)
      .then((found) => {
        setPass(found);
        setLeft(false);
      })
      .catch((caught: unknown) => setError(`${messageOf(caught)} If the visit has ended, call the office for a new link.`))
      .finally(() => setBusy(false));
  };
  return (
    <main className="pt-frame">
      <section className="pt-card ws-stack">
        <h1>Video visit</h1>
        {pass ? (
          <VideoRoom
            pass={pass}
            onLeave={() => {
              setPass(null);
              setLeft(true);
            }}
          />
        ) : (
          <>
            <p>{left ? "You left the visit. You can join again while it is open." : "When you are ready, join the visit. Your browser will ask to use your camera and microphone."}</p>
            <div>
              <button type="button" className="button" disabled={busy || !token} onClick={join}>
                {left ? "Join again" : "Join the visit"}
              </button>
            </div>
          </>
        )}
        {error ? (
          <p className="error" role="alert">
            {error}
          </p>
        ) : null}
      </section>
    </main>
  );
}
