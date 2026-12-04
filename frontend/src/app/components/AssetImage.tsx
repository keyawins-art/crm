import { useEffect, useState } from "react";
import api, { API_BASE_URL, resolveAssetUrl } from "../../lib/api";

interface AssetImageProps {
  src?: string;
  alt: string;
  className?: string;
  fallback?: React.ReactNode;
}

export function AssetImage({ src, alt, className, fallback = null }: AssetImageProps) {
  const resolved = resolveAssetUrl(src);
  const needsNgrokHeader = Boolean(
    resolved && API_BASE_URL.includes("ngrok") && resolved.startsWith(API_BASE_URL)
  );

  const [imgSrc, setImgSrc] = useState<string>(needsNgrokHeader ? "" : resolved);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
    if (!resolved) {
      setImgSrc("");
      return;
    }
    if (!needsNgrokHeader) {
      setImgSrc(resolved);
      return;
    }

    let active = true;
    let objectUrl = "";

    api
      .get(resolved, { responseType: "blob" })
      .then((res) => {
        if (!active) return;
        const blob: Blob = res.data;
        if (!blob || !blob.type.startsWith("image/")) {
          setFailed(true);
          return;
        }
        objectUrl = URL.createObjectURL(blob);
        setImgSrc(objectUrl);
      })
      .catch(() => {
        if (active) setFailed(true);
      });

    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [resolved, needsNgrokHeader]);

  if (!resolved || failed || !imgSrc) {
    return <>{fallback}</>;
  }

  return (
    <img
      src={imgSrc}
      alt={alt}
      className={className}
      onError={() => setFailed(true)}
    />
  );
}
