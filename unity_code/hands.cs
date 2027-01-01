// Помощник R для кода, который репетитор запускает в открытой Unity по кнопке «Сделать в Unity».
// Один шаг: «R.Begin(…)» + код модели, потом отдельным запросом R.End(). Между ними ничего не теряется,
// даже если код упал посередине. Всё, что поменялось в сцене, попадает в Undo одним действием «Репетитор: …»:
// и то, что код создал, и то, что поменял обычным присваиванием, без вызовов Undo.
// Одно дело состоит из нескольких шагов. Где оно началось в Undo, помнит сама Unity (SessionState): так долго, как живёт Undo.
using UnityEditor.SceneManagement;
using UnityEngine.SceneManagement;

static class R
{
    // ------------------------------------------------------------------ для модели

    // Строчка в отчёт: что сделано или что увидел
    public static void Say(object what) => Said.Add(Convert.ToString(what, System.Globalization.CultureInfo.InvariantCulture));

    // Объект сцены по имени или по пути «Level/Player», выключенные тоже
    public static GameObject Find(string name)
    {
        var all = All().ToList();
        var exact = all.Where(g => g.name == name || Path(g.transform) == name.TrimStart('/')).OrderBy(g => g.activeInHierarchy ? 0 : 1).ToList();
        if (exact.Count > 0) return exact[0];
        var near = all.Where(g => g.name.IndexOf(name, StringComparison.OrdinalIgnoreCase) >= 0).Take(8).Select(g => Path(g.transform)).ToList();
        throw new Exception($"В сцене нет объекта «{name}»." + (near.Count > 0 ? " Похожие: " + string.Join(", ", near) : ""));
    }

    public static bool Has(string name) => All().Any(g => g.name == name || Path(g.transform) == name.TrimStart('/'));

    // Компонент на объекте: какой уже есть или новый
    public static T Add<T>(GameObject go) where T : Component => go.TryGetComponent<T>(out var c) ? c : go.AddComponent<T>();

    // Поле в Inspector, в том числе закрытое [SerializeField]: R.Set(mover, "speed", 5f); R.Set(mover, "target", player)
    public static void Set(Object target, string field, object value)
    {
        if (!target) throw new Exception($"R.Set(…, \"{field}\", …): объекта нет");
        if (EditorUtility.IsPersistent(target)) Change(target);
        var so = new SerializedObject(target);
        var p = so.FindProperty(field) ?? so.FindProperty("m_" + char.ToUpperInvariant(field[0]) + field.Substring(1));
        if (p == null)
        {
            var have = new List<string>();
            var it = so.GetIterator();
            for (var enter = true; it.NextVisible(enter); enter = false) have.Add(it.name);
            throw new Exception($"У {target.GetType().Name} нет поля «{field}». Есть: {string.Join(", ", have)}");
        }
        Put(p, value);
        so.ApplyModifiedProperties();
    }

    // Перед правкой файла проекта (материал, клип, ScriptableObject): тогда правка сохранится и её можно будет отменить
    public static T Change<T>(T asset) where T : Object
    {
        Undo.RecordObject(asset, Title);
        if (!Touched.Contains(asset)) Touched.Add(asset);
        return asset;
    }

    // Убрать объект сцены или компонент. Файлы проекта так не удаляются
    public static void Delete(Object what, bool immediate = false)
    {
        if (!what) return;
        if (EditorUtility.IsPersistent(what)) throw new Exception("Файлы проекта я не удаляю: " + AssetDatabase.GetAssetPath(what));
        var part = what as Component;
        var go = part ? part.gameObject : what as GameObject;
        var old = go && Was.TryGetValue(go, out var s) && (!part || ((Component[])s[Parts]).Contains(part));
        if (!old) { Object.DestroyImmediate(what); return; }   // своё же, созданное в этом шаге, отменять незачем
        Undo.FlushUndoRecordObjects();
        if (!part) Settle();   // вернётся он таким, каким был сейчас, поэтому всё, что с ним и его детьми уже сделали, записываем до этого
        Undo.DestroyObjectImmediate(what);
        Watch();
    }

    // Папка внутри Assets, вместе с промежуточными
    public static string Folder(string path)
    {
        path = path.Replace('\\', '/').TrimEnd('/');
        if (path != "Assets" && !path.StartsWith("Assets/")) throw new Exception("Папки только внутри Assets: " + path);
        if (AssetDatabase.IsValidFolder(path)) return path;
        var i = path.LastIndexOf('/');
        AssetDatabase.CreateFolder(Folder(path.Substring(0, i)), path.Substring(i + 1));
        return path;
    }

    // Новый файл проекта из объекта: R.Save(clip, "Assets/Animations/Jump.anim")
    public static T Save<T>(T asset, string path) where T : Object
    {
        Folder(path.Substring(0, Math.Max(0, path.LastIndexOf('/'))));
        if (AssetDatabase.LoadMainAssetAtPath(path)) throw new Exception($"Файл {path} уже есть. Возьми другое имя или поправь его через R.Change.");
        AssetDatabase.CreateAsset(asset, path);
        return asset;
    }

    // Материал нужного цвета с шейдером, который подходит проекту. Если такой файл есть, меняется его цвет
    public static Material Paint(string path, Color color)
    {
        if (!path.EndsWith(".mat")) path += ".mat";
        var m = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (m) { Change(m).color = color; return m; }
        var rp = UnityEngine.Rendering.GraphicsSettings.currentRenderPipeline;
        return Save(new Material(rp ? rp.defaultShader : Shader.Find("Standard")) { color = color }, path);
    }

    // Шрифты TextMeshPro: без них надписей не видно, а Unity открывает своё окно с вопросом. Пакета с ними в проекте может и не быть
    public static void Fonts()
    {
        if (Resources.Load("TMP Settings")) return;
        var how = Type.GetType("TMPro.TMP_PackageResourceImporter, Unity.TextMeshPro")?.GetMethod("ImportResources");
        if (how == null) throw new Exception("TextMeshPro в проекте нет: возьми UnityEngine.UI.Text");
        how.Invoke(null, new object[] { true, false, false });
    }

    public static Color Hex(string hex) => ColorUtility.TryParseHtmlString(hex.StartsWith("#") ? hex : "#" + hex, out var c) ? c : throw new Exception("Непонятный цвет: " + hex);

    // ------------------------------------------------------------------ для репетитора

    const int Parts = 15;

    static Dictionary<string, object> Box
    {
        get
        {
            if (!(AppDomain.CurrentDomain.GetData("Repetitor.Box") is Dictionary<string, object> box))
                AppDomain.CurrentDomain.SetData("Repetitor.Box", box = new Dictionary<string, object>());
            return box;
        }
    }

    static T Kept<T>(string key) where T : new()
    {
        if (!(Box.TryGetValue(key, out var v) && v is T)) Box[key] = v = new T();
        return (T)v;
    }

    static List<string> Said => Kept<List<string>>("said");
    static List<Object> Touched => Kept<List<Object>>("touched");
    static List<GameObject> Born => Kept<List<GameObject>>("born");
    static List<string> Changed => Kept<List<string>>("changed");
    static List<string> Odd => Kept<List<string>>("odd");
    static Dictionary<GameObject, object[]> Was => Kept<Dictionary<GameObject, object[]>>("was");
    static Dictionary<GameObject, int> Row => Kept<Dictionary<GameObject, int>>("row");
    static string Title => Box.TryGetValue("title", out var t) ? (string)t : "Репетитор";

    static string Path(Transform t) => t.parent ? Path(t.parent) + "/" + t.name : t.name;

    static IEnumerable<GameObject> All()
    {
        var roots = new List<GameObject>();
        var stage = PrefabStageUtility.GetCurrentPrefabStage();
        if (stage != null) roots.Add(stage.prefabContentsRoot);
        for (var i = 0; i < SceneManager.sceneCount; i++)
        {
            var scene = SceneManager.GetSceneAt(i);
            if (scene.isLoaded) roots.AddRange(scene.GetRootGameObjects());
        }
        return roots.SelectMany(r => r.GetComponentsInChildren<Transform>(true)).Select(t => t.gameObject);
    }

    // Каким был объект: 0-4 он сам, 5-6 место в дереве, 7-14 положение, 15 его компоненты
    static object[] Shot(GameObject go)
    {
        var t = go.transform;
        var r = t as RectTransform;
        return new object[]
        {
            go.name, go.activeSelf, go.layer, go.tag, (int)GameObjectUtility.GetStaticEditorFlags(go),
            t.parent, t.GetSiblingIndex(),
            t.localPosition, t.localRotation, t.localScale,
            r ? r.anchorMin : default, r ? r.anchorMax : default, r ? r.pivot : default, r ? r.sizeDelta : default, r ? r.anchoredPosition3D : default,
            go.GetComponents<Component>(),
        };
    }

    static bool Same(object[] a, object[] b, int from, int to)
    {
        for (var i = from; i <= to; i++) if (!Equals(a[i], b[i])) return false;
        return true;
    }

    static void Itself(GameObject go, object[] s)
    {
        go.name = (string)s[0];
        if (go.activeSelf != (bool)s[1]) go.SetActive((bool)s[1]);
        go.layer = (int)s[2];
        if (go.tag != (string)s[3]) go.tag = (string)s[3];
        GameObjectUtility.SetStaticEditorFlags(go, (StaticEditorFlags)(int)s[4]);
    }

    static void Pose(Transform t, object[] s)
    {
        t.localPosition = (Vector3)s[7];
        t.localRotation = (Quaternion)s[8];
        t.localScale = (Vector3)s[9];
        if (t is RectTransform r)
        {
            r.anchorMin = (Vector2)s[10];
            r.anchorMax = (Vector2)s[11];
            r.pivot = (Vector2)s[12];
            r.sizeDelta = (Vector2)s[13];
            r.anchoredPosition3D = (Vector3)s[14];
        }
    }

    // ------------------------------------------------------------------ что чьё в Undo

    static string Key(string job, string what) => "Repetitor." + job + "." + what;

    static bool Ours(string name) => name.StartsWith("Репетитор");

    // Всё, что сейчас в Undo, от старого к новому, и то, что она уже отменила сама (Ctrl+Z): тот же список, что в окне Undo History.
    // Щелчки по объектам Unity туда тоже пишет, но отменять там нечего. Список внутренний: не дадут его, обойдёмся номерами шагов (null)
    static (List<string> done, List<string> redo)? Deeds()
    {
        try
        {
            var get = typeof(Undo).GetMethod("GetUndoList", System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Public, null,
                new[] { typeof(List<string>), typeof(int).MakeByRefType(), typeof(bool) }, null);
            if (get == null) return null;
            var all = new List<string>();
            var args = new object[] { all, 0, false };
            get.Invoke(null, args);
            List<string> Real(IEnumerable<string> names) => names.Where(n => n != null && !n.StartsWith("Select") && !n.StartsWith("Clear Selection")).ToList();
            return (Real(all.Take((int)args[1])), Real(all.Skip((int)args[1])));
        }
        catch (Exception) { return null; }
    }

    // Что прибавилось в Undo с первого шага дела: и наше, и её
    static List<string> Since(string job)
    {
        var from = SessionState.GetInt(Key(job, "base"), -1);
        return from < 0 ? null : Deeds()?.done.Skip(from).ToList();
    }

    static void Mark(string job)
    {
        SessionState.SetInt(Key(job, "next"), Undo.GetCurrentGroup());
        SessionState.SetInt(Key(job, "ours"), Since(job)?.Count(Ours) ?? 0);
    }

    // Сцены, с которой работали, больше нет: открыли другую (Unity при этом стирает весь Undo) или всё наше уже отменили и пошли дальше
    static bool Astray(string job)
    {
        if (SessionState.GetInt(Key(job, "ours"), 0) > 0 && Since(job) is List<string> since) return !since.Any(Ours) && !Deeds().Value.redo.Any(Ours);
        var scene = SessionState.GetString(Key(job, "scene"), "+").Substring(1);
        return scene != "" && !Enumerable.Range(0, SceneManager.sceneCount).Any(i => SceneManager.GetSceneAt(i).path == scene);
    }

    // ------------------------------------------------------------------ один шаг

    public static void Begin(string title, string job)
    {
        Box.Clear();
        if (Astray(job)) throw new Exception("Repetitor.Astray");
        Undo.FlushUndoRecordObjects();
        var first = SessionState.GetInt(Key(job, "group"), -1);
        if (first < 0)   // первый шаг: сюда потом и возвращаться
        {
            SessionState.SetInt(Key(job, "base"), Deeds()?.done.Count ?? -1);
            SessionState.SetString(Key(job, "names"), Names());
        }
        Undo.IncrementCurrentGroup();
        Undo.SetCurrentGroupName(title);
        Box["title"] = title;
        Box["job"] = job;
        Box["group"] = Undo.GetCurrentGroup();
        if (first < 0 || first > Undo.GetCurrentGroup()) SessionState.SetInt(Key(job, "group"), Undo.GetCurrentGroup());   // после отмены номера могут пойти заново
        Mark(job);
        foreach (var go in All().ToList())
        {
            Row[go] = Row.Count;
            Was[go] = Shot(go);
        }
        Watch();
    }

    // Дальше Unity сама заметит, что поменяется в компонентах старых объектов
    static void Watch()
    {
        var parts = Was.Keys.Where(g => g).SelectMany(g => g.GetComponents<Component>()).Where(c => c && !(c is Transform)).ToArray<Object>();
        if (parts.Length > 60000) { Odd.Add("сцена очень большая, поля старых компонентов меняй через R.Set"); return; }
        if (parts.Length > 0) Undo.RecordObjects(parts, Title);
    }

    static void Try(Object who, Action what)   // одна неудача не должна бросить остальные объекты на полпути
    {
        try { what(); }
        catch (Exception e) { Odd.Add($"{(who ? who.name : "объект")}: {e.Message}"); }
    }

    static int Depth(Transform t) => t.parent ? Depth(t.parent) + 1 : 0;

    // Записывает в Undo то, что успели сделать обычным кодом. Место, имя и родителя старых объектов сначала возвращает
    // прежние, потом ставит новые уже через Undo. Между этим записываются созданные объекты, в конце новые компоненты
    static void Settle()
    {
        var again = new List<(GameObject go, object[] s, bool moved, bool posed, bool itself, int depth)>();
        foreach (var go in Was.Keys.Where(g => g))
        {
            var old = Was[go];
            var s = Shot(go);
            var home = (Transform)old[5];
            var moved = home != (Transform)s[5] && (home || ReferenceEquals(old[5], null));
            var driven = go.transform is RectTransform r && r.drivenByObject;
            var posed = !driven && !Same(old, s, 7, 14);
            var itself = !Same(old, s, 0, 4);
            if (moved || posed || itself) again.Add((go, s, moved, posed, itself, Depth(go.transform)));
        }
        foreach (var x in again.Where(x => x.moved)) Try(x.go, () => x.go.transform.SetParent(null, false));   // родителя и ребёнка могли поменять местами
        foreach (var (go, s, moved, posed, itself, _) in again)
            Try(go, () =>
            {
                var old = Was[go];
                if (moved) go.transform.SetParent((Transform)old[5], false);
                if (moved || posed) Pose(go.transform, old);
                if (itself) Itself(go, old);
            });
        var fresh = new HashSet<GameObject>(All().Where(g => !Was.ContainsKey(g)));
        foreach (var go in fresh.Where(g => !g.transform.parent || !fresh.Contains(g.transform.parent.gameObject)).ToList())   // дети записываются вместе с родителем
        {
            Try(go, () => Undo.RegisterCreatedObjectUndo(go, Title));
            Born.Add(go);
        }
        foreach (var go in fresh) Was[go] = Shot(go);
        foreach (var (go, s, moved, posed, itself, _) in again.OrderBy(x => x.depth))   // сначала родители
        {
            var t = go.transform;
            Try(go, () =>
            {
                if (moved) Undo.SetTransformParent(t, (Transform)s[5], Title);
                if (moved || posed) { Undo.RecordObject(t, Title); Pose(t, s); }
            });
            Try(go, () => { if (itself) { Undo.RecordObject(go, Title); Itself(go, s); } });
        }
        foreach (var x in again.Where(x => x.moved).OrderBy(x => (int)x.s[6])) Try(x.go, () => x.go.transform.SetSiblingIndex((int)x.s[6]));
        Undo.FlushUndoRecordObjects();
        foreach (var (go, s, moved, posed, itself, _) in again)
        {
            Changed.Add(Path(go.transform) + ": " + string.Join(", ", new[] { moved ? "другой родитель" : posed ? "место или размер" : null, itself ? "имя, слой, tag или галочка" : null }.Where(x => x != null)));
            s[Parts] = Was[go][Parts];
            Was[go] = s;
        }
        foreach (var was in Was.Where(w => w.Key).ToList())
        {
            var now = was.Key.GetComponents<Component>();
            foreach (var c in now.Where(c => c && !(c is Transform) && !((Component[])was.Value[Parts]).Contains(c)))
            {
                Try(was.Key, () => Undo.RegisterCreatedObjectUndo(c, Title));
                Changed.Add($"{Path(was.Key.transform)}: добавлен {c.GetType().Name}");
            }
            was.Value[Parts] = now;
        }
    }

    // Записывает сделанное в Undo и рассказывает, что поменялось. broken: код упал, вернуть всё как было
    public static object End(bool broken = false)
    {
        if (!Box.ContainsKey("group")) return null;   // Unity успела перезагрузить код: начатого шага уже нет
        var group = (int)Box["group"];
        Undo.FlushUndoRecordObjects();
        var gone = Was.Where(w => !w.Key).Select(w => (string)w.Value[0]).ToList();
        Settle();
        foreach (var go in All().Where(PrefabUtility.IsPartOfPrefabInstance).Take(4000).ToList())
            foreach (var c in go.GetComponents<Component>().Where(c => c)) Try(go, () => PrefabUtility.RecordPrefabInstancePropertyModifications(c));
        foreach (var o in Touched.Where(o => o)) EditorUtility.SetDirty(o);
        var made = Born.Where(g => g).Select(g => Path(g.transform) + (g.transform.childCount > 0 ? $" (внутри ещё {g.GetComponentsInChildren<Transform>(true).Length - 1})" : "")).ToList();
        Undo.FlushUndoRecordObjects();
        Undo.SetCurrentGroupName(Title);
        Undo.CollapseUndoOperations(group);
        var job = (string)Box["job"];
        if (broken)
        {
            Undo.RevertAllDownToGroup(group);
            Line(t => Row.TryGetValue(t.gameObject, out var i) ? i : int.MaxValue);
            if (SessionState.GetInt(Key(job, "group"), -1) == group) SessionState.EraseInt(Key(job, "group"));   // этого шага как не было
        }
        AssetDatabase.SaveAssets();
        Undo.IncrementCurrentGroup();
        Mark(job);
        var report = new { said = Said.ToList(), made = Short(made), changed = Short(Changed.Distinct().ToList()), gone = Short(gone), odd = Short(Odd) };
        Box.Clear();
        return report;
    }

    static List<string> Short(List<string> all) => all.Count <= 40 ? all : all.Take(40).Append($"… и ещё {all.Count - 40}").ToList();

    // ------------------------------------------------------------------ всё дело

    // Имена всех объектов по порядку: по ним видно, вся ли сцена вернулась
    static string Names() => string.Join("\n", All().Select(g => Path(g.transform)));

    // Ставит детей внутри каждого родителя по порядку: его Undo не помнит, а в интерфейсе от него зависит, кто поверх кого
    static void Line(Func<Transform, int> place)
    {
        foreach (var row in All().Select(g => g.transform).GroupBy(t => (t.parent, t.gameObject.scene)).Where(r => r.Count() > 1).ToList())
        {
            var i = 0;
            foreach (var t in row.OrderBy(place).ToList()) { if (t.GetSiblingIndex() != i) t.SetSiblingIndex(i); i++; }
        }
    }

    static void Order(List<string> want)
    {
        var at = new Dictionary<string, Queue<int>>();
        for (var i = 0; i < want.Count; i++)
        {
            if (!at.TryGetValue(want[i], out var q)) at[want[i]] = q = new Queue<int>();
            q.Enqueue(i);
        }
        var place = All().Select(g => g.transform).ToDictionary(t => t, t => at.TryGetValue(Path(t), out var q) && q.Count > 0 ? q.Dequeue() : int.MaxValue);
        Line(t => place[t]);
    }

    // Копии открытых сцен в стороне, в Library: сами сцены при этом не сохраняются. Пригодятся, если Undo чего-то не вернёт
    static List<string> Copies(string folder)
    {
        var made = new List<string>();
        for (var i = 0; folder != "" && i < SceneManager.sceneCount; i++)
        {
            try
            {
                var scene = SceneManager.GetSceneAt(i);
                if (!scene.isLoaded || scene.path != "" && new System.IO.FileInfo(scene.path).Length > 200_000_000) continue;
                var file = $"{folder}/{(i > 0 ? i + 1 + " " : "")}{(scene.name == "" ? "Untitled" : scene.name)}.unity";
                if (EditorSceneManager.SaveScene(scene, file, true)) made.Add(file);
            }
            catch (Exception) { }   // это только подстраховка
        }
        return made;
    }

    // Перед первым шагом дела: сохраняем её недописанные материалы и настройки (не сцену) и запоминаем, какая сцена открыта
    public static object Open(string job, string copies = "")
    {
        AssetDatabase.SaveAssets();
        SessionState.SetString(Key(job, "scene"), "+" + SceneManager.GetActiveScene().path);
        return new { copies = Copies(copies) };
    }

    // «Вернуть как было»: отменяет всё, начиная с первого шага дела. sure: отменить и то, что за это время сделала она сама
    public static object Back(string job, bool sure, string copies = "")
    {
        if (EditorApplication.isPlayingOrWillChangePlaymode) return new { state = "playing" };
        if (SessionState.GetString(Key(job, "scene"), "") == "") return new { state = "lost" };   // Unity запускали заново: прошлых отмен в ней нет
        var group = SessionState.GetInt(Key(job, "group"), -1);
        if (group < 0) return new { state = "ok" };   // до сцены дело не дошло
        Undo.FlushUndoRecordObjects();
        if (Astray(job)) return new { state = "lost" };
        var since = Since(job);
        var hers = since == null ? new List<string>() : since.Where(n => !Ours(n)).ToList();
        var later = since == null ? Undo.GetCurrentGroup() > SessionState.GetInt(Key(job, "next"), 0) : hers.Count > 0;
        if (later && !sure) return new { state = "later", hers = Short(hers) };
        if (Undo.GetCurrentGroup() >= group) Undo.RevertAllDownToGroup(group);
        Undo.IncrementCurrentGroup();
        SessionState.EraseString(Key(job, "scene"));
        List<string> Lines(string names) => names.Split('\n').Where(n => n != "").ToList();
        var was = Lines(SessionState.GetString(Key(job, "names"), ""));
        Order(was);
        var now = Lines(Names());
        foreach (var n in now.ToList()) if (was.Remove(n)) now.Remove(n);
        return new { state = "ok", extra = Short(now), lost = Short(was), copies = Copies(copies) };
    }

    // Файлы этого дела: перенесённые на прежние места, новые в корзину Windows. Возвращает, что не получилось
    public static string[] Bin(string[] files, string[] from, string[] to)
    {
        var odd = new List<string>();
        for (var i = 0; i < from.Length; i++)
        {
            var why = AssetDatabase.MoveAsset(from[i], to[i]);
            if (why != "") odd.Add(from[i]);
        }
        foreach (var f in files) if (AssetDatabase.LoadMainAssetAtPath(f) || AssetDatabase.IsValidFolder(f)) if (!AssetDatabase.MoveAssetToTrash(f)) odd.Add(f);
        return odd.ToArray();
    }

    // ------------------------------------------------------------------ мелочи

    static void Put(SerializedProperty p, object v)
    {
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        if (p.isArray && p.propertyType != SerializedPropertyType.String)
        {
            var items = ((System.Collections.IEnumerable)v).Cast<object>().ToList();
            p.arraySize = items.Count;
            for (var i = 0; i < items.Count; i++) Put(p.GetArrayElementAtIndex(i), items[i]);
            return;
        }
        switch (p.propertyType)
        {
            case SerializedPropertyType.Boolean: p.boolValue = Convert.ToBoolean(v); break;
            case SerializedPropertyType.Integer: p.longValue = Convert.ToInt64(v, inv); break;
            case SerializedPropertyType.Float: p.doubleValue = Convert.ToDouble(v, inv); break;
            case SerializedPropertyType.String: p.stringValue = Convert.ToString(v, inv); break;
            case SerializedPropertyType.LayerMask:
                p.intValue = v is LayerMask m ? m.value : v is string layer ? LayerMask.GetMask(layer) : Convert.ToInt32(v); break;
            case SerializedPropertyType.Enum:
                if (v is string name)
                {
                    var i = Array.FindIndex(p.enumNames, n => string.Equals(n, name, StringComparison.OrdinalIgnoreCase));
                    if (i < 0) throw new Exception($"У поля {p.name} нет значения «{name}». Есть: {string.Join(", ", p.enumNames)}");
                    p.enumValueIndex = i;
                }
                else p.intValue = Convert.ToInt32(v);
                break;
            case SerializedPropertyType.ObjectReference:
                var o = v as Object;
                p.objectReferenceValue = o;
                if (o && !p.objectReferenceValue)   // поле ждёт компонент, а дали объект, или наоборот
                {
                    var kind = p.type.Replace("PPtr<$", "").TrimEnd('>');
                    var go = o as GameObject ?? (o as Component)?.gameObject;
                    p.objectReferenceValue = go ? kind == "GameObject" ? (Object)go : go.GetComponent(kind) : null;
                    if (!p.objectReferenceValue) throw new Exception($"Поле {p.name} ждёт {kind}, а это {o.GetType().Name} «{o.name}»");
                }
                break;
            default: p.boxedValue = v; break;
        }
    }
}
