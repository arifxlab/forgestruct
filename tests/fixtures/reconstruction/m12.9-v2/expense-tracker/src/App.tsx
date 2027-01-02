import { useMemo, useReducer, useState } from "react";

import { ExpenseForm } from "./components/ExpenseForm";
import { ExpenseList } from "./components/ExpenseList";
import { initialExpenses, reducer } from "./expenses";

export default function App() {
  const [expenses, dispatch] = useReducer(reducer, initialExpenses);
  const [filter, setFilter] = useState("all");
  const visible = expenses.filter((item) => filter === "all" || item.category === filter);
  const total = useMemo(() => visible.reduce((sum, item) => sum + item.amount, 0), [visible]);

  return (
    <main>
      <h1>Expenses</h1>
      <ExpenseForm onAdd={(expense) => dispatch({ type: "add", expense })} />
      <label>
        Show{" "}
        <select value={filter} onChange={(event) => setFilter(event.target.value)}>
          <option value="all">Everything</option>
          <option value="travel">Travel</option>
          <option value="food">Food</option>
        </select>
      </label>
      <ExpenseList items={visible} onRemove={(id) => dispatch({ type: "remove", id })} />
      <p role="status">Total: {total.toFixed(2)}</p>
    </main>
  );
}
