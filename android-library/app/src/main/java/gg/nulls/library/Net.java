package gg.nulls.library;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import java.io.IOException;

/**
 * Process-wide connectivity state.
 *
 * Without it every request offline waited for the full connect timeout and
 * then retried with backoff, which kept the small worker pool busy for over a
 * minute per request: opening a script or switching tabs queued behind those
 * requests and the interface froze. Requests now fail at once while the
 * device has no validated network, and resume as soon as one appears.
 */
final class Net {
    private Net() {}

    /** Thrown instead of trying the network while the device is offline. */
    static final class Offline extends IOException {
        Offline() { super("Нет подключения к сети."); }
    }

    private static volatile boolean online = true;
    private static volatile boolean watching;

    static boolean online() { return online; }

    /** Fails fast instead of opening a socket that cannot connect. */
    static void require() throws Offline { if (!online) throw new Offline(); }

    /** True for failures that mean "the network is gone", not "the service said no". */
    static boolean isConnectivity(Throwable error) {
        for (Throwable cause = error; cause != null; cause = cause.getCause()) {
            if (cause instanceof Offline
                    || cause instanceof java.net.UnknownHostException
                    || cause instanceof java.net.ConnectException
                    || cause instanceof java.net.NoRouteToHostException
                    || cause instanceof java.net.SocketTimeoutException
                    || cause instanceof javax.net.ssl.SSLException && !online) return true;
        }
        return false;
    }

    static synchronized void watch(Context context, Runnable onChange) {
        if (watching) return;
        ConnectivityManager manager = context.getApplicationContext().getSystemService(ConnectivityManager.class);
        if (manager == null) return;
        watching = true;
        online = current(manager);
        try {
            manager.registerDefaultNetworkCallback(new ConnectivityManager.NetworkCallback() {
                @Override public void onAvailable(Network network) { update(manager, onChange); }
                @Override public void onLost(Network network) { update(manager, onChange); }
                @Override public void onCapabilitiesChanged(Network network, NetworkCapabilities capabilities) { update(manager, onChange); }
            });
        } catch (RuntimeException error) {
            // Too many callbacks or a restricted profile: fall back to "assume online".
            watching = false;
            online = true;
        }
    }

    private static void update(ConnectivityManager manager, Runnable onChange) {
        boolean next = current(manager);
        if (next == online) return;
        online = next;
        if (onChange != null) onChange.run();
    }

    private static boolean current(ConnectivityManager manager) {
        try {
            Network network = manager.getActiveNetwork();
            if (network == null) return false;
            NetworkCapabilities capabilities = manager.getNetworkCapabilities(network);
            return capabilities != null && capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
        } catch (RuntimeException error) {
            return true;
        }
    }
}
