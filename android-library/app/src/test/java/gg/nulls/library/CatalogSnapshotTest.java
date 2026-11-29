package gg.nulls.library;
import org.junit.Test;
import org.json.*;
import java.util.*;
import static org.junit.Assert.*;

/** The published catalog (.github/scripts/catalog.py) must load the same way the per-author path does. */
public class CatalogSnapshotTest {
    private static final String AUTHOR="3877034d-a72b-4aff-8a32-e0a5b7ef5df6",SCRIPT="01a1796b-7367-7d34-8f74-a49118c053cb";
    private static JSONObject catalog()throws JSONException{
        return new JSONObject().put("refreshed_at","2026-11-29T17:00:00Z")
            .put("authors",new JSONArray().put(new JSONObject().put("uuid",AUTHOR).put("name","Evserym").put("username","evserym")).put(new JSONObject().put("uuid","bad").put("name","x")))
            .put("scripts",new JSONArray()
                .put(new JSONObject().put("uuid",SCRIPT).put("name","Character Chooser").put("published_at","2026-10-26T18:33:10Z").put("updated_at","2026-10-26T18:33:05Z").put("author_uuid",AUTHOR).put("author_name","Evserym"))
                .put(new JSONObject().put("uuid","01a1796b-7367-7d34-8f74-a49118c053cc").put("name","Draft").put("published_at","").put("author_uuid",AUTHOR))
                .put(new JSONObject().put("uuid","01a1796b-7367-7d34-8f74-a49118c053cd").put("name","Orphan").put("published_at","2026-10-26T18:33:10Z").put("author_uuid","00000000-0000-0000-0000-000000000000")));
    }
    @Test public void loadsAuthorsAndPublishedScriptsOnly()throws Exception{
        Map<String,JSONObject> authors=new LinkedHashMap<>(),scripts=new LinkedHashMap<>();
        assertTrue(Repository.fillSnapshot(catalog(),authors,scripts));
        assertEquals(Collections.singleton(AUTHOR),authors.keySet());
        assertEquals(Collections.singleton(SCRIPT),scripts.keySet());
        assertEquals("Evserym",scripts.get(SCRIPT).getString("author_name"));
    }
    @Test public void emptyCatalogFallsBackToApi()throws Exception{
        Map<String,JSONObject> authors=new LinkedHashMap<>(),scripts=new LinkedHashMap<>();
        assertFalse(Repository.fillSnapshot(new JSONObject().put("authors",new JSONArray()).put("scripts",new JSONArray()),authors,scripts));
        assertTrue(authors.isEmpty());
    }
    @Test public void connectivityFailuresAreRecognised(){
        assertTrue(Net.isConnectivity(new Net.Offline()));
        assertTrue(Net.isConnectivity(new java.io.IOException("wrap",new java.net.UnknownHostException("scripting.nulls.gg"))));
        assertFalse(Net.isConnectivity(new Api.Failure(403,"Недостаточно прав.")));
    }
}
