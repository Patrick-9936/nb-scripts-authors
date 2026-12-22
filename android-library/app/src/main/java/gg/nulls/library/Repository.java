package gg.nulls.library;
import android.content.Context;
import org.json.*;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;

final class Repository {
    final Api api;
    final Context context;
    private final LinkedHashMap<String,JSONObject> scripts=new LinkedHashMap<>(),authors=new LinkedHashMap<>();
    private final HashMap<String,String> code=new HashMap<>();
    private final ConcurrentHashMap<String,JSONArray> parameterCache=new ConcurrentHashMap<>();
    private final ConcurrentHashMap<String,Boolean> availability=new ConcurrentHashMap<>();
    private int codeBytes=0;
    volatile long refreshed=0;
    volatile boolean indexing=false,cancelIndex=false;
    volatile String indexStatus="Код ещё не индексирован";
    private volatile String cacheAccount="";
    interface Progress { void update(String text); }
    Repository(Context c,Api a){context=c.getApplicationContext();api=a;readCache();}
    synchronized List<JSONObject> scripts(){return new ArrayList<>(scripts.values());}
    synchronized List<JSONObject> authors(){return new ArrayList<>(authors.values());}
    synchronized String code(String id){return code.get(id);}
    synchronized String handle(String id){JSONObject a=authors.get(id);return a==null?"":a.optString("username");}
    synchronized JSONObject author(String id){return authors.get(id);}
    void refresh(Progress progress)throws Exception{
        Localizer language=new Localizer(context);
        String account=api.authenticated()?api.identity().getString("uuid"):"";
        LinkedHashMap<String,JSONObject> nextScripts=new LinkedHashMap<>(),nextAuthors=new LinkedHashMap<>();int fail=0;
        if(!loadSnapshot(nextAuthors,nextScripts)){
        List<String> handles=Core.handles(Api.authorList());int n=0;
        ExecutorService pool=Executors.newFixedThreadPool(Math.min(10,Math.max(1,handles.size())));CompletionService<JSONObject> jobs=new ExecutorCompletionService<>(pool);
        try{for(String handle:handles)jobs.submit(()->{JSONObject author=Core.publicUser(api.request("GET","/users/@"+handle,null));Core.requireUuid(author.optString("uuid"));String id=author.getString("uuid");if(author.optString("username").isEmpty())author.put("username",handle);JSONArray list=api.request("GET","/users/"+id+"/scripts",null).optJSONArray("scripts");if(list==null)throw new IOException("Нет списка скриптов");return new JSONObject().put("author",author).put("scripts",list);});
            for(int job=0;job<handles.size();job++){try{JSONObject result=jobs.take().get();JSONObject author=result.getJSONObject("author");String id=author.getString("uuid");nextAuthors.put(id,author);JSONArray list=result.getJSONArray("scripts");for(int i=0;i<list.length();i++){JSONObject s=Core.publicScript(list.getJSONObject(i));Core.requireUuid(s.optString("uuid"));if(s.optString("published_at").isEmpty())continue;s.put("author_uuid",id);if(s.optString("author_name").isEmpty())s.put("author_name",author.optString("name"));nextScripts.put(s.getString("uuid"),s);}}catch(ExecutionException e){Throwable cause=e.getCause();if(cause instanceof Api.Failure&&(((Api.Failure)cause).status==401||((Api.Failure)cause).status==429))throw (Api.Failure)cause;fail++;}progress.update(language.t("Авторы ")+(++n)+" / "+handles.size());}
        }finally{pool.shutdownNow();}
        if(!handles.isEmpty()&&nextAuthors.isEmpty())throw new IOException("Не удалось получить авторов. Проверьте соединение.");
        }
        String current=api.authenticated()?api.identity().optString("uuid"):"";
        if(!account.equals(current))throw new IOException("Аккаунт изменился. Обновите библиотеку заново.");
        synchronized(this){for(String id:new ArrayList<>(code.keySet())){JSONObject old=scripts.get(id),next=nextScripts.get(id);if(next==null||old==null||!old.optString("updated_at").equals(next.optString("updated_at")))forgetCode(id);}scripts.clear();scripts.putAll(nextScripts);authors.clear();authors.putAll(nextAuthors);code.keySet().retainAll(nextScripts.keySet());codeBytes=code.values().stream().mapToInt(value->value.length()*2).sum();indexStatus="Код ещё не индексирован";refreshed=System.currentTimeMillis();writeCache();}
        progress.update(nextScripts.size()+language.t(" скриптов · ")+nextAuthors.size()+language.t(" авторов")+(fail>0?language.t(" · недоступно: ")+fail:""));
    }
    /** Fills the maps from the published catalog when it is fresh; false means "assemble from the API". */
    static boolean loadSnapshot(Map<String,JSONObject> authors,Map<String,JSONObject> scripts){
        try{
            JSONObject root=new JSONObject(Api.staticCatalog());
            long built=java.time.Instant.parse(root.getString("refreshed_at")).toEpochMilli();
            if(System.currentTimeMillis()-built>Core.CATALOG_MAX_AGE_MS)return false;
            return fillSnapshot(root,authors,scripts);
        }catch(Exception error){return false;}
    }
    /** Separated from the download for tests. */
    static boolean fillSnapshot(JSONObject root,Map<String,JSONObject> authors,Map<String,JSONObject> scripts)throws JSONException{
        JSONArray list=root.getJSONArray("authors"),items=root.getJSONArray("scripts");
        LinkedHashMap<String,JSONObject> a=new LinkedHashMap<>(),s=new LinkedHashMap<>();
        for(int i=0;i<list.length();i++){JSONObject author=Core.publicUser(list.getJSONObject(i));if(!Core.isUuid(author.optString("uuid")))continue;a.put(author.getString("uuid"),author);}
        for(int i=0;i<items.length();i++){JSONObject script=Core.publicScript(items.getJSONObject(i));String id=script.optString("uuid");if(!Core.isUuid(id)||script.optString("published_at").isEmpty()||!a.containsKey(script.optString("author_uuid")))continue;s.put(id,script);}
        if(a.isEmpty())return false;
        authors.putAll(a);scripts.putAll(s);return true;
    }
    List<JSONObject> own()throws Exception{JSONObject me=api.identity();if(me==null)throw new IOException("Требуется вход");JSONArray list=api.request("GET","/users/"+me.getString("uuid")+"/scripts",null).getJSONArray("scripts");List<JSONObject> result=new ArrayList<>();for(int i=0;i<list.length();i++){JSONObject s=Core.publicScript(list.getJSONObject(i));s.put("author_uuid",me.getString("uuid"));if(s.optString("author_name").isEmpty())s.put("author_name",me.optString("name"));result.add(s);}writeOwnCache(me.getString("uuid"),result);return result;}
    JSONArray parameters(String id)throws Exception{Core.requireUuid(id);JSONArray cached=parameterCache.get(id);if(cached!=null)return new JSONArray(cached.toString());JSONArray loaded=api.request("GET","/scripts/"+id+"/parameters",null).getJSONArray("parameters");parameterCache.put(id,new JSONArray(loaded.toString()));return loaded;}
    /** null until probed; the service only reveals author verification through the share endpoint. */
    Boolean knownAvailability(String id){return availability.get(id);}
    boolean checkAvailability(String id)throws Exception{
        Core.requireUuid(id);Boolean cached=availability.get(id);if(cached!=null)return cached;
        boolean value;
        try{api.request("POST","/scripts/"+id+"/share",null);value=true;}
        catch(Api.Failure error){if(error.status==400||error.status==403||error.status==404)value=false;else throw error;}
        availability.put(id,value);return value;
    }
    List<JSONObject> cachedOwn(String account){List<JSONObject> result=new ArrayList<>();if(account==null||account.isEmpty())return result;File file=new File(context.getFilesDir(),"own-scripts.json");try(FileInputStream in=new FileInputStream(file)){JSONObject root=new JSONObject(Api.read(in,8*1024*1024));if(!account.equals(root.optString("account")))return result;JSONArray list=root.optJSONArray("scripts");if(list!=null)for(int i=0;i<list.length();i++)result.add(Core.publicScript(list.getJSONObject(i)));}catch(Exception ignored){}return result;}
    private void writeOwnCache(String account,List<JSONObject> items){try{JSONObject root=new JSONObject().put("account",account).put("scripts",new JSONArray(items));File temporary=new File(context.getFilesDir(),"own-scripts.tmp");try(FileOutputStream output=new FileOutputStream(temporary)){output.write(root.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));}if(!temporary.renameTo(new File(context.getFilesDir(),"own-scripts.json")))temporary.delete();}catch(Exception ignored){}}
    String loadCode(String id)throws Exception{Core.requireUuid(id);String cached=code(id);if(cached!=null)return cached;JSONObject account=api.identity();if(account==null)throw new IOException("Требуется вход");String accountId=account.getString("uuid");String value=Core.clean(api.request("GET","/scripts/"+id+"/content",null).getString("content"));synchronized(this){if(api.authenticated()&&accountId.equals(api.identity().optString("uuid"))&&codeBytes+value.length()*2<=24*1024*1024){code.put(id,value);codeBytes+=value.length()*2;}}return value;}
    void index(Progress p)throws Exception{
        if(indexing)return;Localizer language=new Localizer(context);indexing=true;cancelIndex=false;List<JSONObject> list=scripts();
        int parallel=4;ExecutorService pool=Executors.newFixedThreadPool(parallel);CompletionService<Exception> jobs=new ExecutorCompletionService<>(pool);
        java.util.concurrent.atomic.AtomicLong cooldown=new java.util.concurrent.atomic.AtomicLong();int submitted=0,done=0,failed=0;
        try{
            for(JSONObject item:list){String id=item.getString("uuid");if(code(id)!=null)continue;jobs.submit(()->{
                if(cancelIndex)return null;
                for(int attempt=0;attempt<4&&!cancelIndex;attempt++){
                    long pause=cooldown.get()-System.currentTimeMillis();
                    if(pause>0){try{Thread.sleep(Math.min(pause,4000));}catch(InterruptedException interrupted){Thread.currentThread().interrupt();return null;}}
                    try{loadCode(id);return null;}catch(Api.Failure error){
                        if(error.status==429){long wait=error.retryAfter>0?error.retryAfter*1000L:(700L*(attempt+1));cooldown.accumulateAndGet(System.currentTimeMillis()+wait,Math::max);if(attempt<3)continue;return error;}
                        if(error.status==502||error.status==503){cooldown.accumulateAndGet(System.currentTimeMillis()+500L*(attempt+1),Math::max);if(attempt<3)continue;return error;}
                        return error;
                    }catch(Exception error){return error;}
                }return null;
            });submitted++;}
            if(submitted==0){indexStatus=language.t("Код: ")+code.size()+" / "+list.size();p.update(indexStatus);return;}
            int lastPosted=-1;
            while(done<submitted&&!cancelIndex){
                java.util.concurrent.Future<Exception> future=jobs.poll(200,java.util.concurrent.TimeUnit.MILLISECONDS);
                if(future==null)continue;
                Exception error;
                try{error=future.get();}catch(InterruptedException interrupted){Thread.currentThread().interrupt();break;}
                done++;if(error!=null){if(error instanceof Api.Failure&&((Api.Failure)error).status==401)throw error;failed++;}
                int current=code.size();
                if(current!=lastPosted&&(done%2==0||done==submitted)){lastPosted=current;indexStatus=language.t("Код: ")+current+" / "+list.size()+(failed>0?language.t(" · недоступно: ")+failed:"");p.update(indexStatus);}
            }
            indexStatus=language.t("Код: ")+code.size()+" / "+list.size()+(cancelIndex?language.t(" · приостановлено"):"")+(failed>0?language.t(" · недоступно: ")+failed:"");p.update(indexStatus);
        }finally{cancelIndex=true;pool.shutdownNow();indexing=false;writeCodeCache();}
    }
    private synchronized void readCodeCache(){
        try(FileInputStream input=new FileInputStream(new File(context.getFilesDir(),"indexed-code.json"))){JSONObject saved=new JSONObject(Api.read(input,32*1024*1024));if(!cacheAccount.equals(saved.optString("account"))||cacheAccount.isEmpty())return;JSONArray rows=saved.getJSONArray("rows");for(int i=0;i<rows.length();i++){JSONObject row=rows.getJSONObject(i),script=scripts.get(row.optString("uuid"));String content=row.optString("content");if(script!=null&&script.optString("updated_at").equals(row.optString("updated_at"))&&codeBytes+content.length()*2<=24*1024*1024){code.put(row.getString("uuid"),content);codeBytes+=content.length()*2;}}}catch(Exception ignored){}
    }
    private synchronized void writeCodeCache(){
        if(cacheAccount.isEmpty())return;try{JSONArray rows=new JSONArray();for(Map.Entry<String,String> entry:code.entrySet()){JSONObject script=scripts.get(entry.getKey());if(script!=null)rows.put(new JSONObject().put("uuid",entry.getKey()).put("updated_at",script.optString("updated_at")).put("content",entry.getValue()));}JSONObject saved=new JSONObject().put("account",cacheAccount).put("rows",rows);File temporary=new File(context.getFilesDir(),"indexed-code.tmp");try(FileOutputStream output=new FileOutputStream(temporary)){output.write(saved.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));}if(!temporary.renameTo(new File(context.getFilesDir(),"indexed-code.json")))temporary.delete();}catch(Exception ignored){}
    }
    void flushCodeCache(){writeCodeCache();}
    synchronized void forgetCode(String id){String previous=code.remove(id);if(previous!=null)codeBytes-=previous.length()*2;}
    synchronized void clearAccount(){cancelIndex=true;code.clear();parameterCache.clear();availability.clear();codeBytes=0;indexStatus="Код ещё не индексирован";cacheAccount="";scripts.clear();authors.clear();refreshed=0;File file=new File(context.getFilesDir(),"public-catalog.json");if(file.exists())file.delete();new File(context.getFilesDir(),"indexed-code.json").delete();new File(context.getFilesDir(),"own-scripts.json").delete();}
    synchronized void bindAccount(String id){if(!cacheAccount.isEmpty()&&!cacheAccount.equals(id))clearAccount();cacheAccount=id;if(code.isEmpty())readCodeCache();}
    private synchronized void readCache(){File file=new File(context.getFilesDir(),"public-catalog.json");try(FileInputStream in=new FileInputStream(file)){JSONObject o=new JSONObject(Api.read(in,8*1024*1024));cacheAccount=o.optString("account");JSONArray a=o.getJSONArray("authors"),s=o.getJSONArray("scripts");for(int i=0;i<a.length();i++){JSONObject v=Core.publicUser(a.getJSONObject(i));authors.put(v.getString("uuid"),v);}for(int i=0;i<s.length();i++){JSONObject v=Core.publicScript(s.getJSONObject(i));scripts.put(v.getString("uuid"),v);}refreshed=o.optLong("refreshed");}catch(Exception ignored){}}
    private synchronized void writeCache(){try{JSONObject o=new JSONObject().put("account",cacheAccount).put("refreshed",refreshed).put("authors",new JSONArray(authors.values())).put("scripts",new JSONArray(scripts.values()));File tmp=new File(context.getFilesDir(),"public-catalog.tmp");try(FileOutputStream out=new FileOutputStream(tmp)){out.write(o.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));}if(!tmp.renameTo(new File(context.getFilesDir(),"public-catalog.json")))tmp.delete();}catch(Exception ignored){}}
}
