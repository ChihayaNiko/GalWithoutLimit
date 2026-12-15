using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;

public sealed class StoryPlayback
{
    private readonly JObject nodes;
    private readonly JObject choices;
    private readonly JObject assets;
    private readonly string start;

    public string Title { get; private set; }
    public string CurrentId { get; private set; }
    private JArray Row { get { return (JArray)nodes[CurrentId]; } }
    public string Location { get { return (string)Row[0]; } }
    public string Speaker { get { return (string)Row[1]; } }
    public string Line { get { return (string)Row[2]; } }
    public bool Ended { get { return Options.Count == 0 && Row[3].Type == JTokenType.Null; } }

    public struct Choice
    {
        public readonly string Label;
        public readonly string Target;

        public Choice(string label, string target)
        {
            Label = label;
            Target = target;
        }
    }

    public List<Choice> Options
    {
        get
        {
            var result = new List<Choice>();
            var options = choices[CurrentId] as JArray;
            if (options != null)
                foreach (JObject option in options)
                    result.Add(new Choice((string)option["label"], (string)option["target"]));
            return result;
        }
    }

    public StoryPlayback(string json)
    {
        var bundle = JObject.Parse(json);
        if (bundle["schemaVersion"] == null || bundle["schemaVersion"].Type != JTokenType.Integer ||
            (int)bundle["schemaVersion"] != 1)
            throw new InvalidDataException("需要 schemaVersion: 1 的 story.json。");

        var scene = bundle["scene"] as JObject;
        if (scene == null)
            throw new InvalidDataException("缺少 scene。");

        nodes = scene["nodes"] as JObject;
        choices = scene["choices"] as JObject ?? new JObject();
        assets = bundle["assets"] as JObject;
        start = (string)scene["start"];
        Title = (string)scene["title"];
        if (nodes == null || assets == null || string.IsNullOrEmpty(start) || nodes[start] == null)
            throw new InvalidDataException("缺少 nodes、assets 或有效的起始节点。");

        foreach (var node in nodes.Properties())
        {
            var row = node.Value as JArray;
            if (row == null || row.Count != 4 || row[0].Type != JTokenType.String ||
                row[1].Type != JTokenType.String || row[2].Type != JTokenType.String ||
                (row[3].Type != JTokenType.Null && !IsNode(row[3])))
                throw new InvalidDataException("无效的台词节点：" + node.Name);
        }

        foreach (var entry in choices.Properties())
        {
            var options = entry.Value as JArray;
            if (nodes[entry.Name] == null || options == null)
                throw new InvalidDataException("无效的选项节点：" + entry.Name);
            foreach (var option in options)
            {
                var fields = option as JObject;
                if (fields == null || fields["label"] == null ||
                    fields["label"].Type != JTokenType.String || !IsNode(fields["target"]))
                    throw new InvalidDataException("无效的选项：" + entry.Name);
            }
        }

        Restart();
    }

    private bool IsNode(JToken token)
    {
        return token != null && token.Type == JTokenType.String && nodes[(string)token] != null;
    }

    public void Restart()
    {
        CurrentId = start;
    }

    public void Next()
    {
        if (!Ended && Options.Count == 0)
            CurrentId = (string)Row[3];
    }

    public void Choose(int index)
    {
        CurrentId = Options[index].Target;
    }

    public string BackgroundPath(string bundleDirectory)
    {
        var relative = assets[Location];
        if (relative == null || relative.Type != JTokenType.String)
            return null;

        string entry = (string)relative;
        if (string.IsNullOrWhiteSpace(entry) || Path.IsPathRooted(entry))
            return null;

        string root = Path.GetFullPath(bundleDirectory).TrimEnd(Path.DirectorySeparatorChar,
            Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;
        string path = Path.GetFullPath(Path.Combine(root, entry));
        var comparison = Path.DirectorySeparatorChar == '\\' ? StringComparison.OrdinalIgnoreCase :
            StringComparison.Ordinal;
        return path.StartsWith(root, comparison) ? path : null;
    }
}
