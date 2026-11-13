import { useEffect, useRef, useState } from "react";

/**
 * Optional ambient footage behind the hero and the footer.
 *
 * Drop `hero.mp4` into `features/home/assets/hero/` and `footer.mp4` into
 * `features/home/assets/footer/` (each optionally with a `.webm` and a `.jpg`
 * or `.webp` poster). With no files, each area keeps its plain background.
 * Footage must not show real patients or PHI.
 */
const heroFiles = import.meta.glob<string>("../assets/hero/*.{mp4,webm,jpg,jpeg,webp}", {
  eager: true,
  query: "?url",
  import: "default",
});

const footerFiles = import.meta.glob<string>("../assets/footer/*.{mp4,webm,jpg,jpeg,webp}", {
  eager: true,
  query: "?url",
  import: "default",
});

interface Media {
  webm?: string;
  mp4?: string;
  poster?: string;
}

function collect(files: Record<string, string>): Media {
  const pick = (...extensions: string[]) =>
    Object.entries(files).find(([path]) =>
      extensions.some((extension) => path.toLowerCase().endsWith(extension)),
    )?.[1];
  return { webm: pick(".webm"), mp4: pick(".mp4"), poster: pick(".webp", ".jpg", ".jpeg") };
}

const heroMedia = collect(heroFiles);
const footerMedia = collect(footerFiles);

const has = (media: Media) => Boolean(media.webm ?? media.mp4 ?? media.poster);

export const hasHeroMedia = has(heroMedia);
export const hasFooterMedia = has(footerMedia);

/**
 * A muted, looping background video. It plays for every visitor on arrival and
 * has no pause control (a product decision), including for visitors with
 * reduced motion turned on. With `lazy`, the file is fetched only when the
 * video is about to scroll into view.
 */
function LoopVideo({ media, className, lazy }: { media: Media; className: string; lazy: boolean }) {
  const ref = useRef<HTMLVideoElement>(null);
  const [load, setLoad] = useState(!lazy);

  useEffect(() => {
    const video = ref.current;
    if (!video || load || typeof IntersectionObserver === "undefined") {
      setLoad(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setLoad(true);
          observer.disconnect();
        }
      },
      { rootMargin: "600px 0px" },
    );
    observer.observe(video);
    return () => observer.disconnect();
  }, [load]);

  useEffect(() => {
    const video = ref.current;
    if (!video || !load) return;
    video.muted = true;
    video.load();
    video.play().catch(() => undefined);
  }, [load]);

  if (!media.webm && !media.mp4) {
    return <img className={className} src={media.poster} alt="" loading={lazy ? "lazy" : "eager"} />;
  }

  return (
    <video
      ref={ref}
      className={className}
      autoPlay
      muted
      loop
      playsInline
      preload={lazy ? "none" : "metadata"}
      poster={media.poster}
      aria-hidden="true"
      tabIndex={-1}
    >
      {load && media.webm ? <source src={media.webm} type="video/webm" /> : null}
      {load && media.mp4 ? <source src={media.mp4} type="video/mp4" /> : null}
    </video>
  );
}

export function HeroMedia() {
  return hasHeroMedia ? <LoopVideo media={heroMedia} className="hero-media" lazy={false} /> : null;
}

export function FooterMedia() {
  return hasFooterMedia ? (
    <LoopVideo media={footerMedia} className="footer-media" lazy />
  ) : null;
}
