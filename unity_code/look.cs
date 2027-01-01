// Что сейчас в открытой Unity: сцена, объекты и их настройки, словами. Только смотрит, ничего не меняет.
// Репетитор дописывает в конец строку вроде «return Look.Now(6000);» и выполняет это через Unity Pipeline.
using System.Globalization;
using System.Text;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine.SceneManagement;

static class Look
{
    static string N(double v) => Math.Round(v, 3).ToString("0.###", CultureInfo.InvariantCulture);
    static string V(Vector3 v) => $"({N(v.x)}, {N(v.y)}, {N(v.z)})";
    static string V(Vector2 v) => $"({N(v.x)}, {N(v.y)})";

    static string Cut(string s, int most)
    {
        s = (s ?? "").Replace("\r", "").Replace("\n", " ");
        return s.Length <= most ? s : s.Substring(0, most) + "…";
    }

    public static string Path(Transform t) => t.parent ? Path(t.parent) + "/" + t.name : t.name;

    static string Ref(Object o)
    {
        if (!o) return "не назначено";
        var file = AssetDatabase.GetAssetPath(o);
        var what = o is Component c ? Path(c.transform) : o is GameObject g && file == "" ? Path(g.transform) : o.name;
        return $"{what} ({o.GetType().Name}{(file.StartsWith("Assets/") ? ", " + file : "")})";
    }

    // Значение поля так, как его видно в Inspector
    static string Value(SerializedProperty p)
    {
        switch (p.propertyType)
        {
            case SerializedPropertyType.Integer: return p.longValue.ToString();
            case SerializedPropertyType.Boolean: return p.boolValue ? "да" : "нет";
            case SerializedPropertyType.Float: return N(p.doubleValue);
            case SerializedPropertyType.String: return "\"" + Cut(p.stringValue, 80) + "\"";
            case SerializedPropertyType.Color: return "#" + ColorUtility.ToHtmlStringRGBA(p.colorValue);
            case SerializedPropertyType.ObjectReference: return Ref(p.objectReferenceValue);
            case SerializedPropertyType.Enum:
                var i = p.enumValueIndex;
                return i >= 0 && i < p.enumDisplayNames.Length ? p.enumDisplayNames[i] : p.intValue.ToString();
            case SerializedPropertyType.LayerMask:
                if (p.intValue == 0) return "Nothing";
                if (p.intValue == -1) return "Everything";
                return string.Join(", ", Enumerable.Range(0, 32).Where(n => (p.intValue & (1 << n)) != 0).Select(n => LayerMask.LayerToName(n) is string s && s != "" ? s : "слой " + n));
            case SerializedPropertyType.Vector2: return V(p.vector2Value);
            case SerializedPropertyType.Vector3: return V(p.vector3Value);
            case SerializedPropertyType.Quaternion: return V(p.quaternionValue.eulerAngles);
            case SerializedPropertyType.Vector2Int: return p.vector2IntValue.ToString();
            case SerializedPropertyType.Vector3Int: return p.vector3IntValue.ToString();
            case SerializedPropertyType.Bounds: return $"центр {V(p.boundsValue.center)}, размер {V(p.boundsValue.size)}";
            case SerializedPropertyType.AnimationCurve: return $"кривая, ключей: {p.animationCurveValue.length}";
        }
        if (p.isArray)
        {
            var refs = Enumerable.Range(0, Math.Min(p.arraySize, 6)).Select(n => p.GetArrayElementAtIndex(n)).ToList();
            var simple = refs.Count > 0 && refs.All(x => x.propertyType != SerializedPropertyType.Generic);
            return simple ? "[" + string.Join(", ", refs.Select(Value)) + (p.arraySize > refs.Count ? $", … всего {p.arraySize}" : "") + "]" : $"элементов: {p.arraySize}";
        }
        return "";
    }

    static string Fields(Object o, int most)
    {
        var said = new List<string>();
        var more = 0;
        var so = new SerializedObject(o);
        var it = so.GetIterator();
        for (var enter = true; it.NextVisible(enter); enter = false)
        {
            if (it.propertyPath == "m_Script") continue;
            var v = Value(it);
            if (v == "") continue;
            if (said.Count < most) said.Add($"{it.name} ({it.displayName}) = {v}"); else more++;
        }
        return string.Join("; ", said) + (more > 0 ? $"; и ещё полей: {more}" : "");
    }

    // Один объект целиком: где лежит, какие компоненты и что в них записано
    public static string Of(GameObject go, int most = 40)
    {
        if (!go) return "Такого объекта нет.";
        var s = new StringBuilder();
        var file = AssetDatabase.GetAssetPath(go);
        s.Append($"{Path(go.transform)}{(file != "" ? $" (файл {file})" : "")}: {(go.activeSelf ? "включён" : "ВЫКЛЮЧЕН")}{(go.activeSelf && !go.activeInHierarchy ? ", но выключен родитель" : "")}, tag {go.tag}, layer {LayerMask.LayerToName(go.layer)}");
        if (PrefabUtility.IsPartOfPrefabInstance(go)) s.Append($", префаб {PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(go)}");
        s.Append('\n');
        foreach (var c in go.GetComponents<Component>())
        {
            if (!c) { s.Append("  ПОТЕРЯННЫЙ СКРИПТ (Missing Script)\n"); continue; }
            if (c is RectTransform r)
                s.Append($"  RectTransform: anchoredPosition {V(r.anchoredPosition)}, sizeDelta {V(r.sizeDelta)}, anchors {V(r.anchorMin)}-{V(r.anchorMax)}, pivot {V(r.pivot)}, scale {V(r.localScale)}\n");
            else if (c is Transform t)
                s.Append($"  Transform: position {V(t.localPosition)}, rotation {V(TransformUtils.GetInspectorRotation(t))}, scale {V(t.localScale)}{(t.parent ? ", в мире " + V(t.position) : "")}\n");
            else
            {
                var off = c is Behaviour b && !b.enabled || c is Renderer d && !d.enabled || c is Collider k && !k.enabled;
                var script = c is MonoBehaviour m ? AssetDatabase.GetAssetPath(MonoScript.FromMonoBehaviour(m)) : "";
                s.Append($"  {c.GetType().Name}{(script.StartsWith("Assets/") ? $" ({script})" : "")}{(off ? " ВЫКЛЮЧЕН" : "")}: {Fields(c, most)}\n");
            }
        }
        if (go.transform.childCount > 0) s.Append($"  Внутри: {string.Join(", ", go.transform.Cast<Transform>().Take(20).Select(x => x.name))}{(go.transform.childCount > 20 ? $" и ещё {go.transform.childCount - 20}" : "")}\n");
        return s.ToString();
    }

    static IEnumerable<GameObject> All()
    {
        var roots = new List<GameObject>();
        var stage = PrefabStageUtility.GetCurrentPrefabStage();
        if (stage != null) roots.Add(stage.prefabContentsRoot);
        for (var i = 0; i < SceneManager.sceneCount; i++) if (SceneManager.GetSceneAt(i).isLoaded) roots.AddRange(SceneManager.GetSceneAt(i).GetRootGameObjects());
        return roots.SelectMany(r => r.GetComponentsInChildren<Transform>(true)).Select(t => t.gameObject);
    }

    // Объекты с таким именем или путём «Level/Player», выключенные тоже. Не нашлись: подсказываем похожие
    public static string Named(string name, int most = 40)
    {
        var all = All().ToList();
        var exact = all.Where(g => g.name == name || Path(g.transform) == name.TrimStart('/')).ToList();
        if (exact.Count > 0) return string.Concat(exact.Take(3).Select(g => Of(g, most))) + (exact.Count > 3 ? $"Всего объектов с таким именем: {exact.Count}\n" : "");
        var near = all.Where(g => g.name.IndexOf(name, StringComparison.OrdinalIgnoreCase) >= 0).Take(12).Select(g => Path(g.transform)).ToList();
        return $"Объекта «{name}» в сцене нет." + (near.Count > 0 ? " Похожие: " + string.Join(", ", near) : "") + "\n";
    }

    // Где сейчас объект: по этому видно, двигается ли он в игре
    public static string Where(string name)
    {
        var go = All().FirstOrDefault(g => g.name == name || Path(g.transform) == name.TrimStart('/'));
        if (!go) return "нет такого объекта";
        var t = go.transform;
        return $"position {V(t.position)}, rotation {V(t.eulerAngles)}{(go.activeInHierarchy ? "" : ", выключен")}";
    }

    // Файл проекта: префаб деревом, контроллер и клип по-человечески, остальное по полям
    public static string File(string path, int most = 40)
    {
        var o = AssetDatabase.LoadMainAssetAtPath(path);
        if (!o) return $"Файла {path} в проекте нет.\n";
        var s = new StringBuilder($"{path} ({o.GetType().Name})\n");
        if (o is GameObject go)
        {
            Branch(s, new[] { go.transform }, 1, 6, 4000);
            s.Append(Of(go, most));
        }
        else if (o is AnimatorController a)
        {
            s.Append("  Параметры: " + string.Join(", ", a.parameters.Select(p => $"{p.name} ({p.type})")) + "\n");
            foreach (var l in a.layers)
            {
                s.Append($"  Слой {l.name}, сначала {(l.stateMachine.defaultState ? l.stateMachine.defaultState.name : "ничего")}:\n");
                foreach (var c in l.stateMachine.states)
                    s.Append($"    {c.state.name} [{(c.state.motion ? c.state.motion.name : "без клипа")}] -> {string.Join(", ", c.state.transitions.Select(x => $"{(x.destinationState ? x.destinationState.name : "выход")} ({string.Join(" и ", x.conditions.Select(k => $"{k.parameter} {k.mode} {N(k.threshold)}"))}{(x.hasExitTime ? " exit time " + N(x.exitTime) : "")})"))}\n");
            }
        }
        else if (o is AnimationClip clip)
        {
            s.Append($"  Длина {N(clip.length)} с, {N(clip.frameRate)} кадров в секунду, {(AnimationUtility.GetAnimationClipSettings(clip).loopTime ? "повторяется" : "один раз")}\n");
            foreach (var b in AnimationUtility.GetCurveBindings(clip).Take(40))
                s.Append($"  {(b.path == "" ? "сам объект" : b.path)}: {b.type.Name}.{b.propertyName}, ключей {AnimationUtility.GetEditorCurve(clip, b).length}\n");
            foreach (var b in AnimationUtility.GetObjectReferenceCurveBindings(clip).Take(10))
                s.Append($"  {(b.path == "" ? "сам объект" : b.path)}: {b.type.Name}.{b.propertyName}, кадров {AnimationUtility.GetObjectReferenceCurve(clip, b).Length}\n");
        }
        else s.Append("  " + Fields(o, most) + "\n");
        var inner = AssetDatabase.LoadAllAssetRepresentationsAtPath(path);
        if (inner.Length > 0) s.Append("  Внутри файла: " + string.Join(", ", inner.Take(30).Where(x => x).Select(x => $"{x.name} ({x.GetType().Name})")) + "\n");
        var how = AssetImporter.GetAtPath(path);
        if (how is TextureImporter || how is ModelImporter || how is AudioImporter) s.Append("  Импорт: " + Fields(how, most) + "\n");
        return s.ToString();
    }

    static string Kinds(GameObject go)
    {
        var all = go.GetComponents<Component>().Where(c => !(c is Transform) && !(c is CanvasRenderer)).Select(c => c ? c.GetType().Name : "ПОТЕРЯННЫЙ СКРИПТ");
        return string.Join(", ", all);
    }

    static string Plain(string name)
    {
        var i = name.LastIndexOf(" (");
        return i > 0 && name.EndsWith(")") && int.TryParse(name.Substring(i + 2, name.Length - i - 3), out _) ? name.Substring(0, i) : name;
    }

    static void Branch(StringBuilder s, IEnumerable<Transform> level, int depth, int deep, int most)
    {
        var same = 0;
        string was = null;
        void Rest() { if (same > 0) s.Append(new string(' ', depth * 2)).Append($"… и ещё таких же: {same}\n"); same = 0; }
        foreach (var t in level)
        {
            if (s.Length > most) { s.Append("…\n"); return; }
            var key = Plain(t.name) + Kinds(t.gameObject) + t.childCount;
            if (key == was) { same++; continue; }
            Rest();
            was = key;
            var kinds = Kinds(t.gameObject);
            s.Append(new string(' ', depth * 2)).Append(t.name).Append(kinds != "" ? $" [{kinds}]" : "").Append(t.gameObject.activeSelf ? "" : " (выключен)");
            if (t.childCount > 0 && depth >= deep) s.Append($" … внутри {t.childCount}");
            s.Append('\n');
            if (depth < deep) Branch(s, t.Cast<Transform>(), depth + 1, deep, most);
        }
        Rest();
    }

    // Все объекты, как в окне Hierarchy
    public static string Tree(int most = 6000, int deep = 6)
    {
        var s = new StringBuilder();
        var stage = PrefabStageUtility.GetCurrentPrefabStage();
        if (stage != null)
        {
            s.Append($"Открыт префаб {stage.assetPath}:\n");
            Branch(s, new[] { stage.prefabContentsRoot.transform }, 1, deep, most);
        }
        for (var i = 0; i < SceneManager.sceneCount; i++)
        {
            var scene = SceneManager.GetSceneAt(i);
            s.Append($"Сцена {(scene.name == "" ? "Untitled" : scene.name)}:\n");
            if (scene.isLoaded) Branch(s, scene.GetRootGameObjects().Select(g => g.transform), 1, deep, most);
        }
        return s.ToString();
    }

    public static string Head()
    {
        var s = new StringBuilder();
        var scenes = Enumerable.Range(0, SceneManager.sceneCount).Select(SceneManager.GetSceneAt)
            .Select(x => (x.path == "" ? "Untitled (ещё не сохранена)" : x.path) + (x.isDirty ? ", есть несохранённые правки" : ""));
        var rp = UnityEngine.Rendering.GraphicsSettings.currentRenderPipeline;
        var kind = !rp ? "Built-in" : rp.GetType().Name.StartsWith("Universal") ? "URP" : rp.GetType().Name.StartsWith("HD") ? "HDRP" : rp.GetType().Name;
        var input = new List<string>();
#if ENABLE_LEGACY_INPUT_MANAGER
        input.Add("старый (Input)");
#endif
#if ENABLE_INPUT_SYSTEM
        input.Add("Input System");
#endif
        s.Append($"Unity {Application.unityVersion}, проект «{Application.productName}», сцена: {string.Join("; ", scenes)}.\n");
        s.Append($"Игра {(!EditorApplication.isPlaying ? "не запущена" : EditorApplication.isPaused ? "на паузе" : "ЗАПУЩЕНА")}. Render Pipeline: {kind}. Ввод: {string.Join(" и ", input)}.");
        s.Append($" Вид {(EditorSettings.defaultBehaviorMode == EditorBehaviorMode.Mode2D ? "2D" : "3D")}.");
        if (EditorUtility.scriptCompilationFailed) s.Append(" СКРИПТЫ НЕ СКОМПИЛИРОВАНЫ: есть ошибки.");
        return s.Append('\n').ToString();
    }

    public static string Selected(int most = 14)
    {
        var go = Selection.activeGameObject;
        if (go) return "Выбран объект " + Of(go, most) + (Selection.gameObjects.Length > 1 ? $"  Всего выбрано объектов: {Selection.gameObjects.Length}\n" : "");
        var o = Selection.activeObject;
        if (!o) return "Ничего не выбрано.\n";
        var file = AssetDatabase.GetAssetPath(o);
        return $"Выбран файл {file} ({o.GetType().Name}){(AssetDatabase.IsValidFolder(file) || o is MonoScript ? "" : ": " + Fields(o, most))}\n";
    }

    // Коротко обо всём: это уходит вместе с обычным вопросом
    public static string Now(int most = 4000)
    {
        var s = Head() + Selected();
        return Cut2(s, most / 2) + Tree(Math.Max(600, most - s.Length), 3);
    }

    static string Cut2(string s, int most) => s.Length <= most ? s : s.Substring(0, most) + "…\n";
}
