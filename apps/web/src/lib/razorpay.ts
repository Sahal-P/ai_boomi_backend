import type { Checkout, Confirmation } from "./api/billing";

type RazorpayOptions = {
  key: string;
  subscription_id: string;
  name: string;
  image: string;
  description: string;
  prefill?: { contact: string };
  theme: { color: string };
  handler: (response: Omit<Confirmation, "checkout_id">) => void;
  modal: { ondismiss: () => void };
};

declare global {
  interface Window {
    Razorpay?: new (options: RazorpayOptions) => { open: () => void };
  }
}

let script: Promise<void> | undefined;
export function loadRazorpay(): Promise<void> {
  if (window.Razorpay) return Promise.resolve();
  if (script) return script;
  script = new Promise<void>((resolve, reject) => {
    const element = document.createElement("script");
    element.src = "https://checkout.razorpay.com/v1/checkout.js";
    const timer = window.setTimeout(failed, 10_000);
    function failed() {
      window.clearTimeout(timer);
      element.remove();
      script = undefined;
      reject(new Error("Razorpay checkout could not load"));
    }
    element.onload = () => {
      window.clearTimeout(timer);
      if (window.Razorpay) resolve();
      else failed();
    };
    element.onerror = failed;
    document.head.append(element);
  });
  return script;
}

export async function openRazorpay(checkout: Checkout): Promise<Confirmation | null> {
  await loadRazorpay();
  const Razorpay = window.Razorpay;
  if (!Razorpay) throw new Error("Razorpay checkout could not load");
  return new Promise((resolve) => {
    const widget = new Razorpay({
      key: checkout.key_id,
      subscription_id: checkout.subscription_id,
      name: "FinBoy",
      image: new URL("/brand/finboy-icon-192.png", window.location.origin).href,
      description: "FinBoy Premium · ₹99/month",
      ...(checkout.prefill_contact ? { prefill: { contact: checkout.prefill_contact } } : {}),
      theme: { color: "#fed234" },
      handler: (response) => resolve({ ...response, checkout_id: checkout.checkout_id }),
      modal: { ondismiss: () => resolve(null) },
    });
    widget.open();
  });
}
