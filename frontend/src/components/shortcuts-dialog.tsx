"use client";

/**
 * Help dialog with all keyboard shortcuts ("?" key), mounted once by the app shell.
 * It only shows the SHORTCUTS list; the keys are handled in app-shell (useGlobalShortcuts).
 */

import { SHORTCUTS } from "@/lib/constants";
import { Kbd } from "@/components/ui";
import { Modal } from "@/components/ui/overlays";
import { useUI } from "@/stores/ui";

export function ShortcutsDialog() {
  const open = useUI((s) => s.shortcutsOpen);
  const setOpen = useUI((s) => s.setShortcutsOpen);
  return (
    <Modal
      open={open}
      onOpenChange={setOpen}
      eyebrow="Keyboard"
      title="Fly through your day"
      description="Shortcuts work anywhere outside a text field. On macOS use ⌘ instead of Ctrl."
      className="!w-[620px]"
    >
      <div className="grid gap-x-8 gap-y-2 sm:grid-cols-2">
        {SHORTCUTS.map((s) => (
          <div key={s.keys} className="flex items-center justify-between gap-3 border-b border-line/70 py-1.5 last:border-0">
            <span className="text-[13px] text-ink-2">{s.label}</span>
            <Kbd className="shrink-0 whitespace-nowrap">{s.keys}</Kbd>
          </div>
        ))}
      </div>
    </Modal>
  );
}
