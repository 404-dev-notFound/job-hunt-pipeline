import { greeting } from "./hello";

const root = document.querySelector<HTMLElement>("#app");
if (root) {
  root.textContent = greeting("Job Hunt Pipeline");
}
