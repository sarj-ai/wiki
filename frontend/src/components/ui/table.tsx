import { cn } from "@/lib/utils";

export function Table({
  className,
  ...props
}: Readonly<React.ComponentProps<"table">>) {
  return (
    <table
      className={cn("w-full caption-bottom text-sm", className)}
      data-slot="table"
      {...props}
    />
  );
}

export function TableHeader({
  className,
  ...props
}: Readonly<React.ComponentProps<"thead">>) {
  return (
    <thead
      className={cn("[&_tr]:border-b", className)}
      data-slot="table-header"
      {...props}
    />
  );
}

export function TableBody({
  className,
  ...props
}: Readonly<React.ComponentProps<"tbody">>) {
  return (
    <tbody
      className={cn("[&_tr:last-child]:border-0", className)}
      data-slot="table-body"
      {...props}
    />
  );
}

export function TableRow({
  className,
  ...props
}: Readonly<React.ComponentProps<"tr">>) {
  return (
    <tr
      className={cn("border-b transition-colors", className)}
      data-slot="table-row"
      {...props}
    />
  );
}

export function TableHead({
  className,
  ...props
}: Readonly<React.ComponentProps<"th">>) {
  return (
    <th
      className={cn(
        "text-muted-foreground h-9 px-4 text-start align-middle text-xs font-medium",
        className,
      )}
      data-slot="table-head"
      scope="col"
      {...props}
    />
  );
}

export function TableCell({
  className,
  ...props
}: Readonly<React.ComponentProps<"td">>) {
  return (
    <td
      className={cn("px-4 py-3 align-middle", className)}
      data-slot="table-cell"
      {...props}
    />
  );
}
