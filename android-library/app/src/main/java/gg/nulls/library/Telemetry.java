package gg.nulls.library;
import android.content.Context;
import android.content.SharedPreferences;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.UUID;
import java.util.concurrent.*;
/** Installation and daily activity counts only. Credentials and script contents are never included. */
final class Telemetry {
    private static final ExecutorService network=Executors.newSingleThreadExecutor();private static boolean sending;
    /** Stable but irreversible account id: the server never receives the UUID or a session. */
    private static String usageHash(String uuid){
        try{
            byte[] digest=MessageDigest.getInstance("SHA-256").digest(("script-library-usage:"+uuid).getBytes(StandardCharsets.UTF_8));
            StringBuilder out=new StringBuilder(64);
            for(byte value:digest)out.append(String.format("%02x",value&0xff));
            return out.toString();
        }catch(Exception ignored){return "";}
    }
    static synchronized void record(Context context,Api api){
        SharedPreferences settings=context.getSharedPreferences("settings",0);
        if(!settings.getBoolean("usage_decided",false)||!settings.getBoolean("usage_enabled",false))return;
        SharedPreferences prefs=context.getSharedPreferences("usage",0);String client=prefs.getString("client","");if(client.isEmpty()){client=UUID.randomUUID().toString();prefs.edit().putString("client",client).apply();}
        String account=api.identity()==null?"":api.identity().optString("uuid","");String accountHash=account.isEmpty()?"":usageHash(account);String stamp=(account.isEmpty()?"guest":account)+":"+BuildConfig.VERSION_NAME;
        if(sending||(stamp.equals(prefs.getString("stamp",""))&&System.currentTimeMillis()-prefs.getLong("sent",0)<15*60*1000))return;
        sending=true;final String id=client;network.execute(()->{try{api.telemetry(id,accountHash);prefs.edit().putString("stamp",stamp).putLong("sent",System.currentTimeMillis()).apply();}catch(Exception ignored){}finally{synchronized(Telemetry.class){sending=false;}}});
    }
}
