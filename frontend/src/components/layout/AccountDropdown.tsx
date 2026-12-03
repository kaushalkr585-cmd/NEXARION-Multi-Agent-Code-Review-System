import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { User } from "../../types";
import type { ResourceType } from "../modals/ResourceModal";
import { LogoutIcon, SettingsIcon, UserIcon } from "../icons/Icons";
import { UserAvatar } from "./UserAvatar";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" ? useLayoutEffect : useEffect;

export type AccountMenuSettingsTarget = "personalization" | "profile" | "all";

interface AccountDropdownProps {
  isOpen: boolean;
  user: User;
  triggerRef: React.RefObject<HTMLButtonElement | null>;
  placement?: "top" | "right";
  onClose: () => void;
  onNavigateSettings: (section: AccountMenuSettingsTarget) => void;
  onOpenHelpResource?: (resource: ResourceType) => void;
  onLogout: () => void;
}

const MENU_MARGIN = 10;

export const AccountDropdown: React.FC<AccountDropdownProps> = ({
  isOpen,
  user,
  triggerRef,
  placement = "top",
  onClose,
  onNavigateSettings,
  onOpenHelpResource,
  onLogout,
}) => {
  const menuRef = useRef<HTMLDivElement>(null);
  const [helpExpanded, setHelpExpanded] = useState(false);
  const [coords, setCoords] = useState<{
    top: number;
    left: number;
    width: number;
    maxHeight: number;
    openDirection: "up" | "down" | "right";
  }>({
    top: 0,
    left: 0,
    width: 248,
    maxHeight: 420,
    openDirection: "up",
  });

  useEffect(() => {
    if (!isOpen) {
      setHelpExpanded(false);
    }
  }, [isOpen]);

  useIsomorphicLayoutEffect(() => {
    if (!isOpen || !triggerRef.current || !menuRef.current) return;

    const updatePosition = () => {
      if (!triggerRef.current || !menuRef.current) return;
      const triggerRect = triggerRef.current.getBoundingClientRect();
      const menuRect = menuRef.current.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;

      const desiredWidth =
        placement === "right"
          ? Math.min(256, vw - MENU_MARGIN * 2)
          : Math.min(Math.max(triggerRect.width, 236), 276, vw - MENU_MARGIN * 2);

      const measuredHeight = menuRect.height || 300;
      const maxAvailableHeight = Math.max(180, vh - MENU_MARGIN * 2);

      if (placement === "right") {
        const railRight =
          triggerRef.current.closest("aside")?.getBoundingClientRect().right ??
          triggerRect.right;
        const rightLeft = Math.max(triggerRect.right, railRight) + 10;
        const left =
          rightLeft + desiredWidth <= vw - MENU_MARGIN
            ? rightLeft
            : Math.max(MENU_MARGIN, vw - desiredWidth - MENU_MARGIN);

        const bottomAlignedTop = triggerRect.bottom - Math.min(measuredHeight, maxAvailableHeight);
        const top = Math.max(
          MENU_MARGIN,
          Math.min(bottomAlignedTop, vh - Math.min(measuredHeight, maxAvailableHeight) - MENU_MARGIN)
        );
        setCoords({
          top,
          left,
          width: desiredWidth,
          maxHeight: maxAvailableHeight,
          openDirection: "right",
        });
        return;
      }

      const spaceAbove = triggerRect.top - MENU_MARGIN;
      const spaceBelow = vh - triggerRect.bottom - MENU_MARGIN;
      const openUpward = spaceAbove >= measuredHeight || spaceAbove >= spaceBelow;

      let top: number;
      let maxHeight: number;
      if (openUpward) {
        maxHeight = Math.max(160, spaceAbove - 6);
        const usedHeight = Math.min(measuredHeight, maxHeight);
        top = Math.max(MENU_MARGIN, triggerRect.top - usedHeight - 8);
      } else {
        maxHeight = Math.max(160, spaceBelow - 6);
        top = Math.min(
          triggerRect.bottom + 8,
          vh - Math.min(measuredHeight, maxHeight) - MENU_MARGIN
        );
      }

      const left = Math.max(
        MENU_MARGIN,
        Math.min(triggerRect.left, vw - desiredWidth - MENU_MARGIN)
      );

      setCoords({
        top,
        left,
        width: desiredWidth,
        maxHeight,
        openDirection: openUpward ? "up" : "down",
      });
    };

    updatePosition();
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", updatePosition, true);
    return () => {
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", updatePosition, true);
    };
  }, [isOpen, triggerRef, placement, helpExpanded]);

  useEffect(() => {
    if (!isOpen) return;

    const handlePointerDown = (e: MouseEvent | TouchEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (menuRef.current?.contains(target)) return;
      if (triggerRef.current?.contains(target)) return;
      onClose();
    };

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        triggerRef.current?.focus();
      }
    };

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("touchstart", handlePointerDown, { passive: true });
    window.addEventListener("keydown", handleKeyDown, true);

    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("touchstart", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [isOpen, onClose, triggerRef]);

  if (!isOpen || typeof document === "undefined") return null;

  const helpItems: Array<{ id: ResourceType; label: string }> = [
    { id: "getting-started", label: "Getting started" },
    { id: "docs", label: "Documentation" },
    { id: "security", label: "Security & privacy" },
    { id: "support", label: "Developer support" },
  ];

  const menuContent = (
    <div
      ref={menuRef}
      role="menu"
      aria-label="Account menu"
      data-testid="account-dropdown-menu"
      data-placement={coords.openDirection}
      style={{
        position: "fixed",
        top: coords.top,
        left: coords.left,
        width: coords.width,
        maxHeight: coords.maxHeight,
      }}
      className="z-[80] overflow-y-auto overscroll-contain rounded-2xl bg-[#111113]/95 border border-white/15 shadow-2xl shadow-black/80 backdrop-blur-xl p-1.5 text-neutral-200 animate-account-menu"
    >
      {/* Account Identity */}
      <div className="flex items-center gap-2.5 px-2.5 py-2 mb-1 border-b border-white/10">
        <UserAvatar
          name={user.name}
          avatarUrl={user.avatar_url}
          sizeClass="w-8 h-8"
          textClass="text-xs"
        />
        <div className="min-w-0 flex-1">
          <div className="text-[13px] font-medium text-white truncate">
            {user.name || "Developer"}
          </div>
          {user.email && (
            <div className="text-[11px] text-neutral-400 truncate font-mono">
              {user.email}
            </div>
          )}
        </div>
      </div>

      {/* Primary Account Actions */}
      <div className="space-y-0.5">
        <button
          type="button"
          role="menuitem"
          onClick={() => {
            onClose();
            onNavigateSettings("personalization");
          }}
          className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[13px] text-neutral-200 hover:text-white hover:bg-white/[0.08] active:bg-white/[0.12] transition-colors text-left cursor-pointer"
        >
          <svg
            className="w-4 h-4 text-neutral-400 flex-shrink-0"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.9"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <circle cx="12" cy="12" r="9" />
            <path d="M12 7v5l3 2" />
          </svg>
          <span>Personalization</span>
        </button>

        <button
          type="button"
          role="menuitem"
          onClick={() => {
            onClose();
            onNavigateSettings("profile");
          }}
          className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[13px] text-neutral-200 hover:text-white hover:bg-white/[0.08] active:bg-white/[0.12] transition-colors text-left cursor-pointer"
        >
          <UserIcon className="w-4 h-4 text-neutral-400 flex-shrink-0" />
          <span>Profile</span>
        </button>

        <button
          type="button"
          role="menuitem"
          onClick={() => {
            onClose();
            onNavigateSettings("all");
          }}
          className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[13px] text-neutral-200 hover:text-white hover:bg-white/[0.08] active:bg-white/[0.12] transition-colors text-left cursor-pointer"
        >
          <SettingsIcon className="w-4 h-4 text-neutral-400 flex-shrink-0" />
          <span>Settings</span>
        </button>
      </div>

      <div className="h-px bg-white/10 my-1" />

      {/* Help & Logout */}
      <div className="space-y-0.5">
        <button
          type="button"
          role="menuitem"
          aria-expanded={helpExpanded}
          onClick={() => setHelpExpanded((prev) => !prev)}
          className="w-full flex items-center justify-between gap-2.5 px-2.5 py-2 rounded-xl text-[13px] text-neutral-200 hover:text-white hover:bg-white/[0.08] active:bg-white/[0.12] transition-colors text-left cursor-pointer"
        >
          <span className="flex items-center gap-2.5">
            <svg
              className="w-4 h-4 text-neutral-400 flex-shrink-0"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.9"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <circle cx="12" cy="12" r="10" />
              <circle cx="12" cy="12" r="4" />
              <line x1="4.93" y1="4.93" x2="9.17" y2="9.17" />
              <line x1="14.83" y1="14.83" x2="19.07" y2="19.07" />
              <line x1="14.83" y1="9.17" x2="19.07" y2="4.93" />
              <line x1="4.93" y1="19.07" x2="9.17" y2="14.83" />
            </svg>
            <span>Help</span>
          </span>
          <svg
            className={`w-3.5 h-3.5 text-neutral-400 transition-transform duration-150 ${
              helpExpanded ? "rotate-90" : ""
            }`}
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <polyline points="9 18 15 12 9 6" />
          </svg>
        </button>

        {helpExpanded && (
          <div className="pl-7 pr-1 py-0.5 space-y-0.5">
            {helpItems.map((topic) => (
              <button
                key={topic.id}
                type="button"
                role="menuitem"
                onClick={() => {
                  onClose();
                  if (onOpenHelpResource) {
                    onOpenHelpResource(topic.id);
                  }
                }}
                className="w-full px-2.5 py-1.5 rounded-lg text-xs text-neutral-300 hover:text-white hover:bg-white/[0.08] transition-colors text-left cursor-pointer"
              >
                {topic.label}
              </button>
            ))}
          </div>
        )}

        <button
          type="button"
          role="menuitem"
          onClick={() => {
            onClose();
            onLogout();
          }}
          className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-[13px] text-neutral-200 hover:text-white hover:bg-white/[0.08] active:bg-white/[0.12] transition-colors text-left cursor-pointer"
        >
          <LogoutIcon className="w-4 h-4 text-neutral-400 flex-shrink-0" />
          <span>Log out</span>
        </button>
      </div>
    </div>
  );

  return createPortal(menuContent, document.body);
};
