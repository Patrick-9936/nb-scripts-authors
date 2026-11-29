package gg.nulls.library;
import org.junit.Test;
import org.json.*;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import static org.junit.Assert.*;

/** The app must agree with shared/protocol.json and shared/vectors.json, which every client is tested against. */
public class SharedProtocolTest {
    private static JSONObject read(String name)throws Exception{
        // Gradle runs unit tests from the module directory: android-library/app.
        Path path=Paths.get("..","..","shared",name);
        return new JSONObject(new String(Files.readAllBytes(path),StandardCharsets.UTF_8));
    }
    private static int[] ints(JSONArray array)throws JSONException{int[] out=new int[array.length()];for(int i=0;i<out.length;i++)out[i]=array.getInt(i);return out;}
    private static JSONObject decode(String link,String alphabet,String prefix)throws Exception{
        String encoded=link.substring(prefix.length(),link.indexOf('&'));BigInteger value=BigInteger.ZERO,base=BigInteger.valueOf(62);
        for(char c:encoded.toCharArray())value=value.multiply(base).add(BigInteger.valueOf(alphabet.indexOf(c)));
        byte[] bytes=value.toByteArray();if(bytes.length>1&&bytes[0]==0)bytes=Arrays.copyOfRange(bytes,1,bytes.length);
        return new JSONObject(new String(bytes,StandardCharsets.UTF_8));
    }
    /** Structural equality; Android's org.json has no JSONObject.similar(). */
    private static boolean same(Object a,Object b)throws JSONException{
        if(a instanceof JSONObject&&b instanceof JSONObject){
            JSONObject x=(JSONObject)a,y=(JSONObject)b;if(x.length()!=y.length())return false;
            for(Iterator<String> keys=x.keys();keys.hasNext();){String key=keys.next();if(!y.has(key)||!same(x.get(key),y.get(key)))return false;}
            return true;
        }
        if(a instanceof JSONArray&&b instanceof JSONArray){
            JSONArray x=(JSONArray)a,y=(JSONArray)b;if(x.length()!=y.length())return false;
            for(int i=0;i<x.length();i++)if(!same(x.get(i),y.get(i)))return false;
            return true;
        }
        if(a instanceof Number&&b instanceof Number)return ((Number)a).longValue()==((Number)b).longValue()&&((Number)a).doubleValue()==((Number)b).doubleValue();
        return a.equals(b);
    }
    @Test public void parameterTablesMatchSharedProtocol()throws Exception{
        JSONObject battle=read("protocol.json").getJSONObject("battle");
        JSONArray ids=battle.getJSONArray("ids"),names=battle.getJSONArray("names");
        for(int i=0;i<ids.length();i++){assertEquals(ids.getString(i),Core.BP_IDS[i]);assertEquals(names.getString(i),Core.BP_NAMES[i]);}
        assertArrayEquals(ints(battle.getJSONArray("defaults")),Core.DEFAULT);
        assertArrayEquals(ints(battle.getJSONArray("min")),Core.MIN);
        assertArrayEquals(ints(battle.getJSONArray("max")),Core.MAX);
        Set<Integer> delta=new HashSet<>();for(int i:ints(battle.getJSONArray("delta")))delta.add(i);
        for(int i=0;i<Core.DEFAULT.length;i++)assertEquals("delta "+i,delta.contains(i),Core.delta(i));
    }
    @Test public void battleLinksDecodeToTheSharedPayloads()throws Exception{
        JSONObject protocol=read("protocol.json").getJSONObject("link");
        JSONArray valid=read("vectors.json").getJSONArray("valid");
        for(int i=0;i<valid.length();i++){
            JSONObject item=valid.getJSONObject(i);Set<Integer> banned=new TreeSet<>();JSONArray bans=item.getJSONArray("banned");for(int b=0;b<bans.length();b++)banned.add(bans.getInt(b));
            String link=Core.link(item.getString("script"),item.getString("token"),ints(item.getJSONArray("values")),banned,item.isNull("map")?null:item.getString("map"));
            assertTrue(link.startsWith(protocol.getString("prefix"))&&link.endsWith(protocol.getString("suffix")));
            JSONObject expected=item.getJSONObject("payload"),actual=decode(link,protocol.getString("alphabet"),protocol.getString("prefix"));
            assertTrue(item.getString("name")+": "+actual+" != "+expected,same(actual,expected));
        }
    }
    @Test public void invalidValuesAreRejected()throws Exception{
        JSONArray invalid=read("vectors.json").getJSONArray("invalid");
        for(int i=0;i<invalid.length();i++){JSONObject item=invalid.getJSONObject(i);try{Core.battle(ints(item.getJSONArray("values")));fail(item.getString("name"));}catch(IllegalArgumentException|JSONException expected){}}
    }
}
