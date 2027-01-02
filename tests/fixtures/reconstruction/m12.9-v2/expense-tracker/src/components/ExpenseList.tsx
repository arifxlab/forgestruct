import type { Expense } from "../expenses";

export function ExpenseList({
  items,
  onRemove,
}: {
  items: Expense[];
  onRemove: (id: number) => void;
}) {
  if (items.length === 0) return <p>Nothing to show.</p>;
  return (
    <ul>
      {items.map((item) => (
        <li key={item.id}>
          {item.label}: {item.amount.toFixed(2)}{" "}
          <button type="button" onClick={() => onRemove(item.id)}>
            Remove {item.label}
          </button>
        </li>
      ))}
    </ul>
  );
}
