package gg.nulls.library;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;
import org.json.*;
import java.time.Instant;
import java.util.*;

/**
 * Tells the user when a favorite script changes.
 *
 * Favorites are remembered locally when the account loads them, so the check
 * needs no session: it reads the public catalog published by GitHub Actions
 * and compares each favorite's last change with the version the user last saw.
 * A periodic JobScheduler job (network required, every six hours) posts a
 * notification when the user turned it on in settings; the app also runs the
 * same check after a refresh and shows the result in place.
 */
public final class FavoriteUpdates extends JobService {
    static final String PREFS="favorite-updates",ENABLED="notify_enabled";
    private static final String CHANNEL="favorite_updates";
    private static final int JOB_ID=4107,NOTIFICATION_ID=4107;

    /** Last change of a script: its update, publication or creation, whichever is latest. */
    static long changedAt(JSONObject script){
        long best=0;
        for(String key:new String[]{"updated_at","published_at","created_at"}){
            String value=script.optString(key,"");
            if(value.isEmpty())continue;
            try{best=Math.max(best,Instant.parse(value).toEpochMilli());}catch(Exception ignored){}
        }
        return best;
    }

    /**
     * Pure comparison, shared with the tests: favorites without a recorded version
     * become the baseline; favorites that changed since are returned newest first.
     */
    static List<JSONObject> compare(Collection<JSONObject> scripts,Set<String> favorites,Map<String,Long> seen){
        List<JSONObject> updated=new ArrayList<>();
        for(JSONObject script:scripts){
            String id=script.optString("uuid");
            if(!favorites.contains(id))continue;
            long changed=changedAt(script);
            Long known=seen.get(id);
            if(known==null){seen.put(id,changed);continue;}
            if(changed>known)updated.add(script);
        }
        updated.sort((a,b)->Long.compare(changedAt(b),changedAt(a)));
        return updated;
    }

    private static SharedPreferences prefs(Context context){return context.getSharedPreferences(PREFS,0);}

    /** Called whenever the app loads the account's favorites. */
    static void rememberFavorites(Context context,Set<String> ids){
        prefs(context).edit().putStringSet("ids",new HashSet<>(ids)).apply();
    }
    static Set<String> favorites(Context context){return new HashSet<>(prefs(context).getStringSet("ids",Collections.emptySet()));}
    static void forget(Context context){prefs(context).edit().remove("ids").remove("seen").apply();}

    static Map<String,Long> seen(Context context){
        Map<String,Long> out=new HashMap<>();
        try{JSONObject value=new JSONObject(prefs(context).getString("seen","{}"));for(Iterator<String> keys=value.keys();keys.hasNext();){String key=keys.next();out.put(key,value.getLong(key));}}catch(JSONException ignored){}
        return out;
    }
    static void saveSeen(Context context,Map<String,Long> seen){
        prefs(context).edit().putString("seen",new JSONObject(seen).toString()).apply();
    }
    /** Marks one script as seen at its current version, e.g. when its details are opened. */
    static void markSeen(Context context,JSONObject script){
        Map<String,Long> seen=seen(context);String id=script.optString("uuid");
        if(!seen.containsKey(id))return;
        seen.put(id,Math.max(seen.get(id),changedAt(script)));saveSeen(context,seen);
    }

    /** In-app check after the catalog was refreshed; returns the updated favorites. */
    static List<JSONObject> check(Context context,Collection<JSONObject> scripts){
        Set<String> ids=favorites(context);
        if(ids.isEmpty())return Collections.emptyList();
        Map<String,Long> seen=seen(context);
        List<JSONObject> updated=compare(scripts,ids,seen);
        saveSeen(context,seen);
        return updated;
    }

    static boolean enabled(Context context){return prefs(context).getBoolean(ENABLED,false);}
    static boolean canNotify(Context context){
        return Build.VERSION.SDK_INT<33||context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)==PackageManager.PERMISSION_GRANTED;
    }

    /** Turns the background check on or off. */
    static void setEnabled(Context context,boolean on){
        prefs(context).edit().putBoolean(ENABLED,on).apply();
        JobScheduler scheduler=context.getSystemService(JobScheduler.class);
        if(scheduler==null)return;
        if(!on){scheduler.cancel(JOB_ID);return;}
        JobInfo job=new JobInfo.Builder(JOB_ID,new ComponentName(context,FavoriteUpdates.class))
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
            .setPeriodic(6*60*60*1000L)
            .setPersisted(true)
            .build();
        try{scheduler.schedule(job);}catch(RuntimeException ignored){/* Too many jobs: the in-app check still works. */}
    }

    @Override public boolean onStartJob(JobParameters params){
        Context context=getApplicationContext();
        if(!enabled(context)||favorites(context).isEmpty())return false;
        Thread worker=new Thread(()->{
            boolean retry=false;
            try{
                JSONObject root=new JSONObject(Api.staticCatalog());
                JSONArray items=root.getJSONArray("scripts");List<JSONObject> scripts=new ArrayList<>();
                for(int i=0;i<items.length();i++)scripts.add(items.getJSONObject(i));
                Set<String> notified=new HashSet<>(prefs(context).getStringSet("notified",Collections.emptySet()));
                List<JSONObject> updated=new ArrayList<>();
                // Do not repeat a notification for a version that was already announced.
                for(JSONObject script:check(context,scripts))if(notified.add(script.optString("uuid")+"@"+changedAt(script)))updated.add(script);
                if(notified.size()>500)notified.clear();
                prefs(context).edit().putStringSet("notified",notified).apply();
                if(!updated.isEmpty())notify(context,updated);
            }catch(Exception error){retry=Net.isConnectivity(error);}
            jobFinished(params,retry);
        },"favorite-updates");
        worker.setDaemon(true);
        worker.start();
        return true;
    }
    @Override public boolean onStopJob(JobParameters params){return true;}

    static void notify(Context context,List<JSONObject> updated){
        if(!canNotify(context))return;
        Localizer language=new Localizer(context);
        NotificationManager manager=context.getSystemService(NotificationManager.class);
        if(manager==null)return;
        manager.createNotificationChannel(new NotificationChannel(CHANNEL,language.t("Обновления избранного"),NotificationManager.IMPORTANCE_DEFAULT));
        StringBuilder names=new StringBuilder();
        for(int i=0;i<Math.min(3,updated.size());i++){if(i>0)names.append(", ");names.append(updated.get(i).optString("name"));}
        if(updated.size()>3)names.append(" …");
        Intent open=new Intent(context,MainActivity.class).putExtra("library_action","favorites").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK|Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent tap=PendingIntent.getActivity(context,NOTIFICATION_ID,open,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        Notification notification=new Notification.Builder(context,CHANNEL)
            .setSmallIcon(R.drawable.nav_history)
            .setContentTitle(language.t("Обновились скрипты из избранного")+": "+updated.size())
            .setContentText(names.toString())
            .setStyle(new Notification.BigTextStyle().bigText(names.toString()))
            .setContentIntent(tap)
            .setAutoCancel(true)
            .build();
        try{manager.notify(NOTIFICATION_ID,notification);}catch(SecurityException ignored){/* Permission was revoked meanwhile. */}
    }
}
