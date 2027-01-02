import { LOAF_PRICE, format } from "./prices.js";

const form = document.getElementById("order");
const errors = document.getElementById("errors");
const result = document.getElementById("result");

form.elements.loaves.addEventListener("input", () => {
  document.getElementById("total").value = format(Number(form.elements.loaves.value) * LOAF_PRICE);
});
form.addEventListener("submit", (event) => {
  event.preventDefault();
  const data = new FormData(form);
  const messages = [];
  if (!data.get("name").trim()) messages.push("Enter your name.");
  if (!/^[^@]+@[^@]+$/.test(data.get("email"))) messages.push("Enter a valid email address.");
  errors.replaceChildren(...messages.map((message) => {
    const item = document.createElement("li");
    item.textContent = message;
    return item;
  }));
  result.textContent = messages.length ? "" : `Thank you, ${data.get("name")}. Collect at ${data.get("slot")}.`;
});
