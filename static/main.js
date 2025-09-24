// Register Service Worker and request notifications
if ('serviceWorker' in navigator && 'PushManager' in window) {
    navigator.serviceWorker.register('/static/service-worker.js')
    .then(function(registration) {
        console.log('✅ Service Worker registered with scope:', registration.scope);

        // Ask for notification permission
        Notification.requestPermission().then(permission => {
            console.log('🔔 Notification permission:', permission);
            
            if (permission === 'granted') {
                subscribeUser(); // Only subscribe if allowed
            }
        });
    }).catch(function(err) {
        console.error('❌ Service Worker registration failed:', err);
    });
}

// Subscribe user to push notifications
async function subscribeUser() {
    const registration = await navigator.serviceWorker.ready;

    // Check if already subscribed
    let subscription = await registration.pushManager.getSubscription();

    if (!subscription) {
        // Subscribe new user
        subscription = await registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: urlBase64ToUint8Array(VAPID_PUBLIC_KEY)
        });
    }

    // Send subscription to Flask backend
    await fetch('/save-subscription', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(subscription)
    });

    console.log('✅ User subscribed to push notifications:', subscription);
}

// Helper: Convert VAPID key to Uint8Array
function urlBase64ToUint8Array(base64String) {
    const padding = '='.repeat((4 - base64String.length % 4) % 4);
    const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
    const rawData = window.atob(base64);
    return Uint8Array.from([...rawData].map(char => char.charCodeAt(0)));
}
