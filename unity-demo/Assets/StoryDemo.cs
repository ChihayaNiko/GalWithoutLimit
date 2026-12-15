using System;
using System.IO;
using System.Text;
using UnityEngine;

public sealed class StoryDemo : MonoBehaviour
{
    private StoryPlayback story;
    private Texture2D background;
    private string backgroundPath;
    private string bundlePath;
    private string pathInput;
    private string error;
    private string backgroundError;
    private Vector2 scroll;
    private GUISkin skin;
    private Font chineseFont;

    [RuntimeInitializeOnLoadMethod]
    private static void StartDemo()
    {
        DontDestroyOnLoad(new GameObject("GalWithoutLimit Player").AddComponent<StoryDemo>());
    }

    private void Awake()
    {
        pathInput = Path.Combine(Application.streamingAssetsPath, "story.json");
        if (File.Exists(pathInput))
            LoadStory();
    }

    private void LoadStory()
    {
        try
        {
            string fullPath = Path.GetFullPath(pathInput.Trim().Trim('"'));
            var loaded = new StoryPlayback(File.ReadAllText(fullPath, new UTF8Encoding(false, true)));
            bundlePath = Path.GetDirectoryName(fullPath);
            story = loaded;
            error = null;
            backgroundPath = null;
            RefreshBackground();
        }
        catch (Exception ex)
        {
            error = ex.Message;
        }
    }

    private void RefreshBackground()
    {
        scroll = Vector2.zero;
        backgroundError = null;
        string nextPath = null;
        try
        {
            nextPath = story.BackgroundPath(bundlePath);
            if (nextPath != null && nextPath == backgroundPath && background != null)
                return;

            ClearBackground();
            backgroundPath = nextPath;
            if (nextPath == null)
                return;

            background = new Texture2D(2, 2);
            if (!background.LoadImage(File.ReadAllBytes(nextPath), true))
                throw new InvalidDataException("无法解码背景图，请使用 JPEG 或 PNG。");
        }
        catch (Exception ex)
        {
            ClearBackground();
            backgroundError = ex.Message;
        }
    }

    private void ClearBackground()
    {
        if (background != null)
            Destroy(background);
        background = null;
    }

    private void OnDestroy()
    {
        ClearBackground();
        if (skin != null)
            Destroy(skin);
        if (chineseFont != null)
            Destroy(chineseFont);
    }

    private void OnGUI()
    {
        if (skin == null)
        {
            skin = Instantiate(GUI.skin);
            chineseFont = Font.CreateDynamicFontFromOSFont(
                new[] { "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC" }, 17);
            if (chineseFont != null)
                skin.font = chineseFont;
            skin.label.wordWrap = true;
        }

        GUI.skin = skin;
        var screen = new Rect(0, 0, Screen.width, Screen.height);
        GUI.DrawTexture(screen, Texture2D.blackTexture);
        if (background != null)
            GUI.DrawTexture(screen, background, ScaleMode.ScaleAndCrop);

        GUILayout.BeginArea(new Rect(16, 16, Mathf.Max(1, Screen.width - 32), 112), GUI.skin.box);
        GUILayout.Label("打开导出包中的 story.json");
        GUILayout.BeginHorizontal();
        pathInput = GUILayout.TextField(pathInput);
        if (GUILayout.Button("加载", GUILayout.Width(72)))
            LoadStory();
        GUILayout.EndHorizontal();
        if (!string.IsNullOrEmpty(error))
            GUILayout.Label(error);
        GUILayout.EndArea();

        if (story == null)
            return;

        float height = Mathf.Min(300, Mathf.Max(1, Screen.height - 160));
        GUILayout.BeginArea(new Rect(16, Screen.height - height - 16,
            Mathf.Max(1, Screen.width - 32), height), GUI.skin.box);
        GUILayout.Label(story.Title + " · " + story.Location);
        if (backgroundError != null)
            GUILayout.Label(backgroundError);

        scroll = GUILayout.BeginScrollView(scroll);
        GUILayout.Label(story.Speaker);
        GUILayout.Label(story.Line);
        var options = story.Options;
        for (int i = 0; i < options.Count; i++)
        {
            if (GUILayout.Button(options[i].Label))
            {
                story.Choose(i);
                RefreshBackground();
            }
        }
        GUILayout.EndScrollView();

        GUILayout.BeginHorizontal();
        if (story.Ended)
            GUILayout.Label("故事结束");
        else if (options.Count == 0 && GUILayout.Button("下一句"))
        {
            story.Next();
            RefreshBackground();
        }
        if (GUILayout.Button("重新开始"))
        {
            story.Restart();
            RefreshBackground();
        }
        GUILayout.EndHorizontal();
        GUILayout.EndArea();
    }
}
