import { Upload } from "lucide-react";
import { useId, useRef, useState } from "react";

/**
 * A classic upload box: drop files on it or click to choose. Files over `maxMb` or of a
 * type not in `accept` are refused with a message; the rest go to `onFiles`. Uploading
 * them is the caller's (for example `features/documents/api.ts`).
 */
export function FileUpload({
  onFiles,
  accept,
  multiple = true,
  maxMb = 25,
  label = "Drop files here or click to browse",
  disabled,
}: {
  onFiles: (files: File[]) => void;
  /** Like the input's `accept`: ".pdf,.png" or "image/*". */
  accept?: string;
  multiple?: boolean;
  maxMb?: number;
  label?: string;
  disabled?: boolean;
}) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [refused, setRefused] = useState<string[]>([]);
  const [chosen, setChosen] = useState<string[]>([]);

  const allowed = (file: File) => {
    if (!accept) return true;
    const name = file.name.toLowerCase();
    return accept
      .split(",")
      .map((part) => part.trim().toLowerCase())
      .some((rule) =>
        rule.startsWith(".")
          ? name.endsWith(rule)
          : rule.endsWith("/*")
            ? file.type.startsWith(rule.slice(0, -1))
            : file.type === rule,
      );
  };

  const take = (list: FileList | null) => {
    if (!list || disabled) return;
    const files = Array.from(list).slice(0, multiple ? undefined : 1);
    const good: File[] = [];
    const bad: string[] = [];
    for (const file of files) {
      if (!allowed(file)) bad.push(`${file.name}: this kind of file is not accepted`);
      else if (file.size > maxMb * 1024 * 1024) bad.push(`${file.name}: larger than ${maxMb} MB`);
      else good.push(file);
    }
    setRefused(bad);
    setChosen(good.map((file) => file.name));
    if (good.length) onFiles(good);
  };

  return (
    <div>
      <label
        htmlFor={id}
        className={drag ? "cc-upload cc-drag" : "cc-upload"}
        onDragOver={(event) => {
          event.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDrag(false);
          take(event.dataTransfer.files);
        }}
      >
        <Upload size={28} aria-hidden />
        <span>{label}</span>
        {chosen.length ? (
          <ul>
            {chosen.map((name) => (
              <li key={name}>{name}</li>
            ))}
          </ul>
        ) : null}
      </label>
      <input
        ref={input}
        id={id}
        type="file"
        hidden
        accept={accept}
        multiple={multiple}
        disabled={disabled}
        onChange={(event) => {
          take(event.target.files);
          event.target.value = "";
        }}
      />
      {refused.map((message) => (
        <p key={message} className="cc-field-error" role="alert">
          {message}
        </p>
      ))}
    </div>
  );
}
