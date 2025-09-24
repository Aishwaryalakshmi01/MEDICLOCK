// Listen for push events and show a notification
self.addEventListener("push", (event) => {
  console.log("📩 Push event received:", event);

  let payload = { title: "MediClock", body: "You have a notification." };

  try {
    if (event.data) {
      const text = event.data.text();
      console.log("📦 Raw push data:", text);

      try {
        // If JSON → parse
        payload = JSON.parse(text);
      } catch (err) {
        console.warn("⚠️ Not JSON, using as text");
        payload = { title: "MediClock", body: text };   // ✅ use raw text as body
      }
    }
  } catch (e) {
    console.error("❌ Failed to parse push data:", e);
  }

  event.waitUntil(
    self.registration.showNotification(payload.title || "MediClock", {
      body: payload.body || "Reminder",
      icon: "/static/icons/medicine.png",
      badge: "/static/icons/badge.png",
      vibrate: [200, 100, 200],
      tag: "medicine-reminder"
    })
  );
});
