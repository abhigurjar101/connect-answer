/** Thin, feature-detected wrappers over the browser speech APIs. */

interface RecognitionResultEvent {
  results: ArrayLike<ArrayLike<{ transcript: string }>>;
}

interface Recognition {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: RecognitionResultEvent) => void) | null;
  onend: (() => void) | null;
  onerror: (() => void) | null;
  start(): void;
  stop(): void;
}

type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const source = window as unknown as {
    SpeechRecognition?: RecognitionCtor;
    webkitSpeechRecognition?: RecognitionCtor;
  };
  return source.SpeechRecognition ?? source.webkitSpeechRecognition ?? null;
}

export const canSpeak = typeof window !== "undefined" && "speechSynthesis" in window;
export const canListen = recognitionCtor() !== null;

export function speak(text: string): void {
  if (!canSpeak) return;
  const plain = text.replace(/\*\*/g, "").replace(/^- /gm, "").trim();
  if (!plain) return;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(new SpeechSynthesisUtterance(plain));
}

export function stopSpeaking(): void {
  if (canSpeak) window.speechSynthesis.cancel();
}

/** Starts one spoken question. Returns a function that stops listening. */
export function listen(onText: (text: string) => void, onEnd: () => void): () => void {
  const Ctor = recognitionCtor();
  if (!Ctor) {
    onEnd();
    return () => undefined;
  }
  const recognition = new Ctor();
  recognition.lang = "en-US";
  recognition.interimResults = false;
  recognition.maxAlternatives = 1;
  recognition.onresult = (event) => {
    const text = event.results[0]?.[0]?.transcript?.trim();
    if (text) onText(text);
  };
  recognition.onend = onEnd;
  recognition.onerror = onEnd;
  recognition.start();
  return () => recognition.stop();
}
