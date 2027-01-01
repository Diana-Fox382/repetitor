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

    static string Key(string job, string what) => "Repetitor." + job + "." + what;

    static void Mark(string job)   // докуда дошли: всё, что в Undo позже, сделали уже не мы
    {
        SessionState.SetInt(Key(job, "next"), Undo.GetCurrentGroup());
        SessionState.SetInt(Key(job, "deeds"), Deeds());
    }

    public static void Begin(string title, string job)
    {
        Undo.IncrementCurrentGroup();
        Undo.SetCurrentGroupName(title);
        Box.Clear();
        Box["title"] = title;
        Box["job"] = job;
        Box["group"] = Undo.GetCurrentGroup();
        if (SessionState.GetInt(Key(job, "group"), -1) < 0) SessionState.SetInt(Key(job, "group"), Undo.GetCurrentGroup());
        Mark(job);
        foreach (var go in All().ToList()) Was[go] = Shot(go);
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
        if (broken) Undo.RevertAllDownToGroup(group);
        AssetDatabase.SaveAssets();
        Undo.IncrementCurrentGroup();
        Mark((string)Box["job"]);
        var report = new { said = Said.ToList(), made = Short(made), changed = Short(Changed.Distinct().ToList()), gone = Short(gone), odd = Short(Odd) };
        Box.Clear();
        return report;
    }

    static List<string> Short(List<string> all) => all.Count <= 40 ? all : all.Take(40).Append($"… и ещё {all.Count - 40}").ToList();

    // Сколько в Undo настоящих правок: щелчки по объектам Unity тоже туда пишет, но отменять там нечего.
    // Список внутренний; если его не дадут, обойдёмся счётчиком шагов (-1)
    static int Deeds()
    {
        try
        {
            var undo = new List<string>();
            var get = typeof(Undo).GetMethod("GetRecords", System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic, null,
                new[] { typeof(List<string>), typeof(List<string>) }, null);
            if (get == null) return -1;
            get.Invoke(null, new object[] { undo, new List<string>() });
            return undo.Count(n => !n.StartsWith("Select") && !n.StartsWith("Clear Selection"));
        }
        catch (Exception) { return -1; }
    }

    // Имена всех объектов по порядку: по ним видно, вся ли сцена вернулась
    static string Names() => string.Join("\n", All().Select(g => Path(g.transform)));

    // Порядок детей внутри родителя: его Undo не помнит, а в интерфейсе от него зависит, кто поверх кого
    static void Order(List<string> want)
    {
        var at = new Dictionary<string, Queue<int>>();
        for (var i = 0; i < want.Count; i++)
        {
            if (!at.TryGetValue(want[i], out var q)) at[want[i]] = q = new Queue<int>();
            q.Enqueue(i);
        }
        var now = All().Select(g => g.transform).ToList();
        var place = now.ToDictionary(t => t, t => at.TryGetValue(Path(t), out var q) && q.Count > 0 ? q.Dequeue() : int.MaxValue);
        foreach (var row in now.GroupBy(t => (t.parent, t.gameObject.scene.name)).Where(r => r.Count() > 1))
        {
            var i = 0;
            foreach (var t in row.OrderBy(t => place[t]).ToList()) { if (t.GetSiblingIndex() != i) t.SetSiblingIndex(i); i++; }
        }
    }

    // Перед первым шагом дела: сохраняем её недописанные материалы и настройки (не сцену) и запоминаем, что было в сцене
    public static object Open(string job)
    {
        AssetDatabase.SaveAssets();
        SessionState.SetString(Key(job, "names"), "+" + Names());
        return new { playing = EditorApplication.isPlayingOrWillChangePlaymode };
    }

    // «Вернуть как было»: отменяет всё, начиная с первого шага дела. sure: отменить и то, что сделали после нас.
    // before: дело, которое было перед этим: теперь последнее оно
    public static object Back(string job, bool sure, string before)
    {
        if (EditorApplication.isPlayingOrWillChangePlaymode) return new { state = "playing" };
        var names = SessionState.GetString(Key(job, "names"), "");
        if (names == "") return new { state = "lost" };   // Unity запускали заново: прошлых отмен в ней нет
        var group = SessionState.GetInt(Key(job, "group"), -1);
        if (group < 0) return new { state = "ok", extra = new string[0], lost = new string[0] };   // до сцены дело не дошло
        Undo.FlushUndoRecordObjects();
        int deeds = Deeds(), ours = SessionState.GetInt(Key(job, "deeds"), -1);
        var later = Undo.GetCurrentGroup() > SessionState.GetInt(Key(job, "next"), 0) && (deeds < 0 || ours < 0 || deeds > ours);
        if (later && !sure) return new { state = "later" };
        if (Undo.GetCurrentGroup() >= group) Undo.RevertAllDownToGroup(group);
        Undo.IncrementCurrentGroup();
        SessionState.EraseString(Key(job, "names"));
        if (before != "") Mark(before);
        var was = names.Substring(1).Split('\n').ToList();
        Order(was);
        var now = Names().Split('\n').ToList();
        foreach (var n in now.ToList()) if (was.Remove(n)) now.Remove(n);
        return new { state = "ok", extra = Short(now), lost = Short(was) };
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
