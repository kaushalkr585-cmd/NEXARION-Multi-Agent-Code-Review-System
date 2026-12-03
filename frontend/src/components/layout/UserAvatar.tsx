import React, { useEffect, useState } from "react";

interface UserAvatarProps {
  name?: string | null;
  avatarUrl?: string | null;
  sizeClass?: string;
  textClass?: string;
  className?: string;
}

/**
 * Circular user avatar with automatic fallback initial on missing or failed image load.
 */
export const UserAvatar: React.FC<UserAvatarProps> = ({
  name,
  avatarUrl,
  sizeClass = "w-9 h-9",
  textClass = "text-xs",
  className = "",
}) => {
  const [hasError, setHasError] = useState(false);

  useEffect(() => {
    setHasError(false);
  }, [avatarUrl]);

  const trimmedName = (name || "").trim();
  const initial = trimmedName ? trimmedName.charAt(0).toUpperCase() : "U";
  const showImage = Boolean(avatarUrl && avatarUrl.trim() && !hasError);

  if (showImage) {
    return (
      <img
        src={avatarUrl!}
        alt={trimmedName || "User avatar"}
        onError={() => setHasError(true)}
        className={`${sizeClass} rounded-full aspect-square object-cover border border-white/15 flex-shrink-0 select-none ${className}`}
        draggable={false}
      />
    );
  }

  return (
    <div
      aria-hidden="true"
      className={`${sizeClass} rounded-full aspect-square bg-neutral-800 border border-white/15 flex items-center justify-center ${textClass} font-semibold text-white flex-shrink-0 select-none ${className}`}
    >
      {initial}
    </div>
  );
};
