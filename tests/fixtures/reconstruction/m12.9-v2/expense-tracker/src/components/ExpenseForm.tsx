import { useState, type FormEvent } from "react";

import type { Expense } from "../expenses";

export function ExpenseForm({ onAdd }: { onAdd: (expense: Omit<Expense, "id">) => void }) {
  const [label, setLabel] = useState("");
  const [amount, setAmount] = useState("");

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!label || Number.isNaN(Number.parseFloat(amount))) return;
    onAdd({ label, amount: Number.parseFloat(amount), category: "food" });
    setLabel("");
    setAmount("");
  }

  return (
    <form onSubmit={submit}>
      <input aria-label="Label" value={label} onChange={(event) => setLabel(event.target.value)} />
      <input
        aria-label="Amount"
        type="number"
        step="0.01"
        value={amount}
        onChange={(event) => setAmount(event.target.value)}
      />
      <button type="submit">Add expense</button>
    </form>
  );
}
