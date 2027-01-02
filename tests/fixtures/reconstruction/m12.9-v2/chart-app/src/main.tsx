import { createRoot } from "react-dom/client";
import { LineChart } from "synthetic-charts";

createRoot(document.getElementById("root")!).render(<LineChart values={[1, 2, 3]} />);
