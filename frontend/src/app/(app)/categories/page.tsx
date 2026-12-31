/**
 * Categories page (/categories): cards with task counts, plus create, edit and delete.
 * Keywords matter: the backend uses them to put new tasks in the right category.
 */
"use client";

import * as React from "react";
import Link from "next/link";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowUpRight, FolderKanban, MoreHorizontal, PencilLine, Plus, Trash2 } from "lucide-react";
import { api, errorMessage } from "@/lib/api";
import { useCategories } from "@/lib/hooks";
import type { Category } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button, EmptyState, ErrorState, Field, Input, Skeleton, Textarea } from "@/components/ui";
import { ConfirmDialog, Menu, Modal } from "@/components/ui/overlays";
import { PageHeader } from "@/components/page-header";

// Ready-made colours in the edit dialog. The first one is the default.
const SWATCHES = ["#D9482B", "#1F4D3F", "#A66A12", "#3B5B8C", "#7A4B8F", "#2E7D7A", "#B0527A", "#6B6F3A", "#7C7569", "#1A1917"];

// State of the edit dialog. No id means a new category. Keywords are one comma-separated string while editing.
interface FormState {
  id?: string;
  name: string;
  description: string;
  color: string;
  keywords: string;
}

const EMPTY_FORM: FormState = { name: "", description: "", color: SWATCHES[0], keywords: "" };

export default function CategoriesPage() {
  const qc = useQueryClient();
  const categories = useCategories();
  // null = dialog closed. The delete question works the same way with toDelete.
  const [form, setForm] = React.useState<FormState | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [toDelete, setToDelete] = React.useState<Category | null>(null);
  const [deleting, setDeleting] = React.useState(false);

  const items = categories.data ?? [];

  /** Reloads everything that shows a category name, colour or count. */
  async function refresh() {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["categories"] }),
      qc.invalidateQueries({ queryKey: ["dashboard"] }),
      qc.invalidateQueries({ queryKey: ["tasks"] }),
    ]);
  }

  /** Creates or updates the category, depending on whether the form has an id. */
  async function save() {
    if (!form) return;
    const name = form.name.trim();
    if (!name) {
      toast.error("Give the category a name.");
      return;
    }
    // Clean up the typed list: lower case, no empty parts, at most 40 keywords.
    const keywords = form.keywords
      .split(",")
      .map((k) => k.trim().toLowerCase())
      .filter(Boolean)
      .slice(0, 40);
    setSaving(true);
    try {
      if (form.id) {
        await api.patch(`/categories/${form.id}`, { name, description: form.description.trim(), color: form.color, keywords });
        toast.success(`Updated “${name}”.`);
      } else {
        await api.post("/categories", { name, description: form.description.trim(), color: form.color, keywords });
        toast.success(`Created “${name}”. New tasks about these keywords will be classified here.`);
      }
      await refresh();
      setForm(null);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  /** Deletes the category. The backend moves its tasks to "Other", so no task is lost. */
  async function remove() {
    if (!toDelete) return;
    setDeleting(true);
    try {
      await api.del(`/categories/${toDelete.id}`);
      toast.success(`Deleted “${toDelete.name}”. Its tasks were moved to Other.`);
      await refresh();
      setToDelete(null);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div>
      <PageHeader
        eyebrow="Organise"
        title="Categories"
        description="Twelve built-in categories cover the shape of a working day. Add your own with keywords, and tasks mentioning them are classified automatically."
        actions={
          <Button variant="signal" size="sm" onClick={() => setForm({ ...EMPTY_FORM })}>
            <Plus className="h-3.5 w-3.5" /> New category
          </Button>
        }
      />

      {categories.isLoading ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-40 rounded-2xl" />
          ))}
        </div>
      ) : categories.isError ? (
        <ErrorState message={errorMessage(categories.error)} onRetry={() => void categories.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState icon={<FolderKanban className="h-5 w-5" />} title="No categories yet" description="Create one to group related work." />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {items.map((c) => {
            const total = c.total_count ?? 0;
            // The API sends a fraction between 0 and 1.
            const pct = Math.round((c.completion_rate ?? 0) * 100);
            return (
              <article key={c.id} className="card group relative flex flex-col overflow-hidden p-4 transition-shadow hover:shadow-[var(--shadow-card)]">
                <span className="absolute inset-x-0 top-0 h-[3px]" style={{ backgroundColor: c.color }} aria-hidden />
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-white" style={{ backgroundColor: c.color }}>
                      <FolderKanban className="h-4 w-4" />
                    </span>
                    <div className="min-w-0">
                      <Link href={`/categories/${c.slug}`} className="block truncate font-display text-[18px] leading-tight tracking-[-0.01em] text-ink hover:text-orange">
                        {c.name}
                      </Link>
                      <div className="mono mt-0.5 flex items-center gap-1.5 text-[10px] uppercase tracking-[0.12em] text-muted">
                        {c.is_system ? "Built in" : "Custom"}
                        {c.active_count || c.completed_count ? ` · ${c.active_count ?? 0} open` : ""}
                      </div>
                    </div>
                  </div>
                  {/* Card menu: open, edit, delete */}
                  <Menu
                    trigger={
                      <button
                        type="button"
                        aria-label={`Actions for ${c.name}`}
                        className="flex h-7 w-7 items-center justify-center rounded-full text-muted hover:bg-surface-2 hover:text-ink"
                      >
                        <MoreHorizontal className="h-4 w-4" />
                      </button>
                    }
                    items={[
                      { label: "Open tasks", icon: <ArrowUpRight />, onSelect: () => window.location.assign(`/categories/${c.slug}`) },
                      {
                        label: "Edit",
                        icon: <PencilLine />,
                        onSelect: () =>
                          setForm({
                            id: c.id,
                            name: c.name,
                            description: c.description ?? "",
                            color: c.color,
                            keywords: (c.keywords ?? []).join(", "),
                          }),
                      },
                      {
                        label: "Delete",
                        icon: <Trash2 />,
                        danger: true,
                        separatorBefore: true,
                        onSelect: () => setToDelete(c),
                      },
                    ]}
                  />
                </div>

                {c.description ? <p className="mt-2.5 line-clamp-2 text-[13px] leading-snug text-ink-2">{c.description}</p> : null}

                {/* First five keywords, then a count of the rest */}
                {(c.keywords ?? []).length > 0 ? (
                  <div className="mt-2.5 flex flex-wrap gap-1">
                    {(c.keywords ?? []).slice(0, 5).map((k) => (
                      <span key={k} className="rounded-md bg-surface-2 px-1.5 py-0.5 text-[11px] text-muted">
                        {k}
                      </span>
                    ))}
                    {(c.keywords ?? []).length > 5 ? <span className="px-1 text-[11px] text-muted">+{(c.keywords ?? []).length - 5}</span> : null}
                  </div>
                ) : null}

                {/* Task counts and progress bar */}
                <div className="mt-auto grid grid-cols-4 gap-2 border-t border-line pt-3.5 text-center">
                  <div>
                    <div className="mono text-[15px] font-semibold text-ink">{c.active_count ?? 0}</div>
                    <div className="text-[10.5px] text-muted">Open</div>
                  </div>
                  <div>
                    <div className="mono text-[15px] font-semibold text-pine">{c.completed_count ?? 0}</div>
                    <div className="text-[10.5px] text-muted">Done</div>
                  </div>
                  <div>
                    <div className={cn("mono text-[15px] font-semibold", (c.overdue_count ?? 0) > 0 ? "text-orange" : "text-ink")}>{c.overdue_count ?? 0}</div>
                    <div className="text-[10.5px] text-muted">Overdue</div>
                  </div>
                  <div>
                    <div className="mono text-[15px] font-semibold text-ink">{total ? `${pct}%` : "—"}</div>
                    <div className="text-[10.5px] text-muted">Done rate</div>
                  </div>
                </div>
                <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-surface-2">
                  <div className="h-full rounded-full bg-pine transition-all" style={{ width: `${pct}%` }} />
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Create / edit dialog */}
      <Modal
        open={!!form}
        onOpenChange={(open) => {
          if (!open) setForm(null);
        }}
        eyebrow={form?.id ? "Edit category" : "New category"}
        title={form?.id ? "Tune this category" : "Create a category"}
        description="Keywords help the classifier route new tasks and natural-language captures here. You can always re-file a task manually."
        footer={
          <>
            <Button variant="outline" size="sm" onClick={() => setForm(null)}>
              Cancel
            </Button>
            <Button variant="signal" size="sm" loading={saving} onClick={() => void save()} disabled={!form?.name.trim()}>
              {form?.id ? "Save changes" : "Create category"}
            </Button>
          </>
        }
      >
        {form ? (
          <div className="space-y-3.5">
            <Field label="Name" htmlFor="cat-name">
              <Input id="cat-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} maxLength={60} placeholder="e.g. Side project" />
            </Field>
            <Field label="Description" htmlFor="cat-desc">
              <Textarea id="cat-desc" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} rows={2} maxLength={400} placeholder="What belongs here?" />
            </Field>
            <Field label="Colour" hint="Pick a signal colour or enter a hex value.">
              <div className="flex flex-wrap items-center gap-1.5">
                {SWATCHES.map((hex) => (
                  <button
                    key={hex}
                    type="button"
                    aria-label={`Use colour ${hex}`}
                    aria-pressed={form.color.toLowerCase() === hex.toLowerCase()}
                    onClick={() => setForm({ ...form, color: hex })}
                    className={cn(
                      "h-7 w-7 rounded-full border-2 transition-transform",
                      form.color.toLowerCase() === hex.toLowerCase() ? "scale-110 border-ink" : "border-transparent hover:scale-105",
                    )}
                    style={{ backgroundColor: hex }}
                  />
                ))}
                <Input
                  aria-label="Custom hex colour"
                  value={form.color}
                  onChange={(e) => setForm({ ...form, color: e.target.value })}
                  className="mono !h-8 w-[104px] !text-[12px]"
                  maxLength={7}
                />
              </div>
            </Field>
            <Field label="Keywords" htmlFor="cat-keywords" hint="Comma separated. A task mentioning any keyword is a candidate for this category.">
              <Input
                id="cat-keywords"
                value={form.keywords}
                onChange={(e) => setForm({ ...form, keywords: e.target.value })}
                placeholder="side project, launch, landing page"
              />
            </Field>
          </div>
        ) : null}
      </Modal>

      {/* Delete question. Built-in categories can be deleted too, but get a stronger warning. */}
      <ConfirmDialog
        open={!!toDelete}
        onOpenChange={(open) => {
          if (!open) setToDelete(null);
        }}
        title={`Delete “${toDelete?.name}”?`}
        description={
          toDelete?.is_system
            ? "This is one of the built-in categories. Deleting it is permanent — tasks in it move to Other. You could rename it or change its colour instead."
            : "Tasks in this category move to Other — nothing is deleted except the category itself."
        }
        confirmLabel="Delete category"
        loading={deleting}
        onConfirm={() => void remove()}
      />
    </div>
  );
}
