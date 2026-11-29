package gg.nulls.library;

import android.os.Process;
import android.util.Log;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Background pool for UI-initiated work.
 *
 * A plain fixed pool lets any RuntimeException thrown by a task reach the
 * thread's uncaught handler, which kills the whole process, and it throws
 * RejectedExecutionException at the caller once the activity has shut it
 * down. Both turned short network hiccups into crashes. Tasks here run at
 * background priority so they do not compete with drawing, and failures are
 * logged instead of terminating the app.
 */
final class SafeExecutor extends ThreadPoolExecutor {
    private static final String TAG = "ScriptLibrary";

    SafeExecutor(int threads) {
        super(threads, threads, 30, TimeUnit.SECONDS, new LinkedBlockingQueue<>(), factory());
        allowCoreThreadTimeOut(true);
    }

    private static ThreadFactory factory() {
        AtomicInteger counter = new AtomicInteger();
        return runnable -> {
            Thread thread = new Thread(() -> {
                Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND);
                runnable.run();
            }, "library-worker-" + counter.incrementAndGet());
            thread.setDaemon(true);
            return thread;
        };
    }

    @Override public void execute(Runnable task) {
        if (task == null || isShutdown()) return;
        try {
            super.execute(() -> {
                try {
                    task.run();
                } catch (Throwable error) {
                    Log.w(TAG, "Background task failed", error);
                }
            });
        } catch (RejectedExecutionException ignored) {
            // The activity is closing; the result would have nowhere to go.
        }
    }
}
