/**
 * One category (/categories/<slug>): the normal task workspace, locked to that category.
 * The category is looked up in the cached category list, so there is no separate request for it.
 */
"use client";

import * as React from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { FolderKanban } from "lucide-react";
import { useCategories } from "@/lib/hooks";
import { EmptyState, Skeleton } from "@/components/ui";
import { TaskWorkspace } from "@/components/task-workspace";

export default function CategoryPage() {
  const params = useParams<{ slug: string }>();
  const slug = params?.slug ?? "";
  const categories = useCategories();
  const category = (categories.data ?? []).find((c) => c.slug === slug);

  // Wait for the list first. Otherwise "not found" would flash while it is loading.
  if (categories.isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-3 w-24" />
        <Skeleton className="h-10 w-72" />
        <Skeleton className="h-4 w-96 max-w-full" />
        <Skeleton className="h-11 rounded-2xl" />
        <Skeleton className="h-64 rounded-2xl" />
      </div>
    );
  }

  if (!category) {
    return (
      <EmptyState
        icon={<FolderKanban className="h-5 w-5" />}
        title="Category not found"
        description="It may have been renamed or deleted. Browse all categories to find where your tasks live."
        action={
          <Link href="/categories" className="text-[13px] font-medium text-orange hover:underline">
            Back to categories
          </Link>
        }
      />
    );
  }

  // The built-in job category also links to the Job Applications page, where that work is managed.
  return (
    <TaskWorkspace
      viewKey={`category-${category.slug}`}
      apiView="all"
      title={
        <span className="inline-flex items-center gap-2.5">
          <span className="h-3 w-3 shrink-0 rounded-full" style={{ backgroundColor: category.color }} />
          {category.name}
        </span>
      }
      description={category.is_system && category.slug === "job-applications" ? (
        <>{category.description} <Link href="/jobs" className="font-medium text-orange hover:underline">Open application workspace</Link></>
      ) : category.description || `Open tasks classified under ${category.name}.`}
      categorySlug={category.slug}
    />
  );
}
