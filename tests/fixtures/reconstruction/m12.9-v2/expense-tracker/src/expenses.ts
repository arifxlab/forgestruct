export type Expense = { id: number; label: string; amount: number; category: string };
export type Action =
  | { type: "add"; expense: Omit<Expense, "id"> }
  | { type: "remove"; id: number };

export const initialExpenses: Expense[] = [
  { id: 1, label: "Train ticket", amount: 24.5, category: "travel" },
  { id: 2, label: "Lunch", amount: 11.2, category: "food" },
];

export function reducer(state: Expense[], action: Action): Expense[] {
  switch (action.type) {
    case "add": {
      const id = Math.max(0, ...state.map((item) => item.id)) + 1;
      return [...state, { ...action.expense, id }];
    }
    case "remove":
      return state.filter((item) => item.id !== action.id);
  }
}
