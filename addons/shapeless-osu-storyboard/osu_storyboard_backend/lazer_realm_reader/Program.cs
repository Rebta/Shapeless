// Safe read-only osu!lazer client.realm beatmap & file-hash exporter for Shapeless.
// Copies client.realm to a temporary snapshot first so osu!lazer's live DB is never locked or modified.
using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using Realms;

static class Program
{
    static string GetString(IRealmObjectBase? obj, string prop)
    {
        if (obj == null) return "";
        try
        {
            var v = obj.DynamicApi.Get<string?>(prop);
            return v ?? "";
        }
        catch
        {
            try
            {
                var rv = obj.DynamicApi.Get<RealmValue>(prop);
                return rv.Type == RealmValueType.String ? (rv.AsString() ?? "") : "";
            }
            catch
            {
                return "";
            }
        }
    }

    static bool GetBool(IRealmObjectBase? obj, string prop)
    {
        if (obj == null) return false;
        try { return obj.DynamicApi.Get<bool>(prop); }
        catch { return false; }
    }

    static int GetInt(IRealmObjectBase? obj, string prop)
    {
        if (obj == null) return 0;
        try { return obj.DynamicApi.Get<int>(prop); }
        catch
        {
            try { return (int)obj.DynamicApi.Get<long>(prop); }
            catch { return 0; }
        }
    }

    static IRealmObjectBase? GetObj(IRealmObjectBase? obj, string prop)
    {
        if (obj == null) return null;
        try { return obj.DynamicApi.Get<IRealmObjectBase?>(prop); }
        catch { return null; }
    }

    static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            Console.Error.WriteLine("Usage: LazerRealmExporter <client.realm> <output.json>");
            return 2;
        }

        string realmSrc = Path.GetFullPath(args[0]);
        string outPath = Path.GetFullPath(args[1]);
        if (!File.Exists(realmSrc))
        {
            Console.Error.WriteLine($"client.realm not found: {realmSrc}");
            return 3;
        }

        string tempDir = Path.Combine(Path.GetTempPath(), $"shapeless_lazer_snap_{Guid.NewGuid():N}");
        Directory.CreateDirectory(tempDir);
        string snapPath = Path.Combine(tempDir, "client.realm");

        try
        {
            // Snapshot copy guarantees zero interference with a running osu!lazer client
            File.Copy(realmSrc, snapPath, overwrite: true);

            var config = new RealmConfiguration(snapPath)
            {
                IsDynamic = true,
                IsReadOnly = true,
            };

            var results = new List<Dictionary<string, object>>();

            using (var realm = Realm.GetInstance(config))
            {
                var sets = realm.DynamicApi.All("BeatmapSet");
                foreach (var setObj in sets)
                {
                    if (setObj == null || GetBool(setObj, "DeletePending"))
                        continue;

                    var fileMap = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                    try
                    {
                        var filesList = setObj.DynamicApi.GetList<IRealmObjectBase>("Files");
                        foreach (var usage in filesList)
                        {
                            string fname = GetString(usage, "Filename");
                            var fObj = GetObj(usage, "File");
                            string hash = GetString(fObj, "Hash");
                            if (!string.IsNullOrWhiteSpace(fname) && !string.IsNullOrWhiteSpace(hash))
                            {
                                fileMap[fname.Replace('\\', '/')] = hash;
                            }
                        }
                    }
                    catch { }

                    if (fileMap.Count == 0)
                        continue;

                    string title = "";
                    string titleUnicode = "";
                    string artist = "";
                    string artistUnicode = "";
                    string creator = "";
                    string audioFile = "";
                    string bgFile = "";
                    var osuFiles = new List<string>();

                    try
                    {
                        var beatmaps = setObj.DynamicApi.GetList<IRealmObjectBase>("Beatmaps");
                        foreach (var bm in beatmaps)
                        {
                            if (bm == null) continue;
                            var meta = GetObj(bm, "Metadata");
                            if (meta != null && string.IsNullOrEmpty(title))
                            {
                                title = GetString(meta, "Title");
                                titleUnicode = GetString(meta, "TitleUnicode");
                                artist = GetString(meta, "Artist");
                                artistUnicode = GetString(meta, "ArtistUnicode");
                                audioFile = GetString(meta, "AudioFile");
                                bgFile = GetString(meta, "BackgroundFile");
                                var author = GetObj(meta, "Author");
                                creator = GetString(author, "Username");
                            }
                        }
                    }
                    catch { }

                    bool hasOsb = false;
                    foreach (var kv in fileMap)
                    {
                        if (kv.Key.EndsWith(".osb", StringComparison.OrdinalIgnoreCase))
                            hasOsb = true;
                        else if (kv.Key.EndsWith(".osu", StringComparison.OrdinalIgnoreCase))
                            osuFiles.Add(kv.Key);
                    }

                    string setId = "";
                    try
                    {
                        var rv = setObj.DynamicApi.Get<RealmValue>("ID");
                        setId = rv.ToString() ?? "";
                    }
                    catch { }

                    var entry = new Dictionary<string, object>
                    {
                        ["id"] = setId,
                        ["online_id"] = GetInt(setObj, "OnlineID"),
                        ["title"] = title,
                        ["title_unicode"] = titleUnicode,
                        ["artist"] = artist,
                        ["artist_unicode"] = artistUnicode,
                        ["creator"] = creator,
                        ["audio_file"] = audioFile,
                        ["background_file"] = bgFile,
                        ["has_osb"] = hasOsb,
                        ["osu_files"] = osuFiles,
                        ["files"] = fileMap,
                    };
                    results.Add(entry);
                }
            }

            var outDir = Path.GetDirectoryName(outPath);
            if (!string.IsNullOrEmpty(outDir))
                Directory.CreateDirectory(outDir);

            string tmpOut = outPath + ".tmp";
            var payload = new Dictionary<string, object>
            {
                ["version"] = 1,
                ["source_realm"] = realmSrc,
                ["beatmapset_count"] = results.Count,
                ["beatmapsets"] = results,
            };
            var jsonOpts = new JsonSerializerOptions { WriteIndented = false };
            File.WriteAllText(tmpOut, JsonSerializer.Serialize(payload, jsonOpts));
            File.Move(tmpOut, outPath, overwrite: true);
            Console.WriteLine($"Exported {results.Count} beatmapsets.");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Realm export failed: {ex.Message}");
            return 1;
        }
        finally
        {
            try
            {
                if (Directory.Exists(tempDir))
                    Directory.Delete(tempDir, recursive: true);
            }
            catch { }
        }
    }
}
