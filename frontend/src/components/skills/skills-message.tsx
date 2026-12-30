import { Button } from "@/components/ui/button";

export function SkillsMessage({
  action,
  onAction,
  title,
}: Readonly<{
  action?: string;
  onAction?: () => void;
  title: string;
}>) {
  return (
    <div className="flex flex-col items-center gap-4 px-4 py-16 text-center">
      <p className="text-sm font-medium">{title}</p>
      {action ? (
        <Button
          className="bg-card"
          onClick={onAction}
          size="sm"
          variant="outline"
        >
          {action}
        </Button>
      ) : null}
    </div>
  );
}
