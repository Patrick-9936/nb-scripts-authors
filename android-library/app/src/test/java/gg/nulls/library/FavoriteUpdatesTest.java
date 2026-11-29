package gg.nulls.library;
import org.junit.Test;
import org.json.*;
import java.util.*;
import static org.junit.Assert.*;

public class FavoriteUpdatesTest {
    private static JSONObject script(String id,String updated,String map)throws JSONException{
        JSONObject s=new JSONObject().put("uuid",id).put("name","Script "+id).put("description","about "+id).put("published_at","2026-01-01T00:00:00Z").put("updated_at",updated);
        if(map!=null)s.put("user_map_id",map);return s;
    }
    @Test public void newFavoritesAreBaselineAndLaterChangesAreReported()throws Exception{
        List<JSONObject> before=Arrays.asList(script("a","2026-11-01T00:00:00Z",null),script("b","2026-11-02T00:00:00Z",null),script("c","2026-11-03T00:00:00Z",null));
        Set<String> favorites=new HashSet<>(Arrays.asList("a","b"));Map<String,Long> seen=new HashMap<>();
        assertTrue(FavoriteUpdates.compare(before,favorites,seen).isEmpty());
        assertEquals(new HashSet<>(Arrays.asList("a","b")),seen.keySet());
        List<JSONObject> after=Arrays.asList(script("a","2026-11-01T00:00:00Z",null),script("b","2026-11-20T00:00:00Z",null),script("c","2026-11-25T00:00:00Z",null));
        List<JSONObject> updated=FavoriteUpdates.compare(after,favorites,seen);
        assertEquals(1,updated.size());assertEquals("b",updated.get(0).getString("uuid"));
    }
    @Test public void libraryFiltersAndProfileSearch()throws Exception{
        long now=java.time.Instant.parse("2026-11-29T00:00:00Z").toEpochMilli();
        JSONObject fresh=script("a","2026-11-28T00:00:00Z",null),old=script("b","2026-05-01T00:00:00Z","m1");
        assertTrue(Core.passes(fresh,1,0,null,now));assertFalse(Core.passes(old,1,0,null,now));
        assertTrue(Core.passes(old,0,2,null,now));assertFalse(Core.passes(fresh,0,2,null,now));
        assertTrue(Core.passes(fresh,0,1,Collections.singleton("a"),now));assertFalse(Core.passes(old,0,1,Collections.singleton("a"),now));
        assertEquals(1,Core.searchScripts(Arrays.asList(fresh,old),"ABOUT B").size());
        assertEquals(2,Core.searchScripts(Arrays.asList(fresh,old)," ").size());
    }
}
