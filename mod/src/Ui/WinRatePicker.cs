using System;
using System.Collections.Generic;
using System.Text;
using Godot;
using SpireAdvisor.Advisor;
using SpireAdvisor.Decisions;

namespace SpireAdvisor.Ui;

/// <summary>Adds hover details and a seat chooser to an existing win-rate label.</summary>
internal sealed class WinRatePicker
{
    private readonly MenuButton _button;
    private readonly PopupMenu _menu;
    private IReadOnlyList<WinRateOption>? _options;
    private int _selected;

    public Action<int>? SelectionRequested;

    public WinRatePicker(Control anchor)
    {
        _button = new MenuButton
        {
            Name = "SpireAdvisorWinRatePicker",
            MouseDefaultCursorShape = Control.CursorShape.PointingHand,
            FocusMode = Control.FocusModeEnum.None,
            Visible = false,
        };
        var empty = new StyleBoxEmpty();
        foreach (string style in new[] { "normal", "hover", "pressed", "focus" })
        {
            _button.AddThemeStyleboxOverride(style, empty);
        }
        anchor.AddChild(_button);
        _button.SetAnchorsAndOffsetsPreset(Control.LayoutPreset.FullRect);
        _menu = _button.GetPopup();
        if (Hud.BodyFont is { } font)
        {
            _menu.AddThemeFontOverride("font", font);
        }
        _button.AboutToPopup += RefreshMenu;
        _button.VisibilityChanged += () => { if (!_button.IsVisibleInTree()) HideMenu(); };
        _menu.IdPressed += id =>
        {
            SelectionRequested?.Invoke((int)id);
            HideMenu();
        };
    }

    public void SetOptions(IReadOnlyList<WinRateOption>? options, int selected)
    {
        if (!GodotObject.IsInstanceValid(_button))
        {
            return;
        }
        if (ReferenceEquals(options, _options) && selected == _selected)
        {
            return;
        }
        bool changedSelection = selected != _selected;
        _options = options;
        _selected = selected;
        _button.Visible = options != null;
        if (options == null)
        {
            HideMenu();
            _button.TooltipText = "";
            return;
        }

        var tooltip = new StringBuilder();
        foreach (WinRateOption option in options)
        {
            tooltip.AppendLine(Describe(option));
        }
        tooltip.AppendLine(Labels.Chinese
            ? "团队胜率由本机模型估算。资源影响以其他队友的平均资源分为基准，\n显示血量比例、药水和金币让团队估值高或低多少个百分点（pp）。\n不统计伤害、支援或操作表现。"
            : "Team win is a local estimate. Resource impact shows how many percentage points (pp)\nHP, potions and gold add or subtract compared with the other players' average score.\nDamage, support and play quality are excluded.");
        tooltip.Append(Labels.Chinese ? "点击选择显示对象" : "Click to choose a view");
        string text = tooltip.ToString();
        bool changedText = _button.TooltipText != text;
        if (changedText)
        {
            _button.TooltipText = text;
        }
        if (_menu.ItemCount != options.Count || (_menu.Visible && (changedText || changedSelection)))
        {
            RefreshMenu();
        }
    }

    public void HideMenu()
    {
        if (GodotObject.IsInstanceValid(_menu) && _menu.Visible)
        {
            _menu.Hide();
        }
    }

    private void RefreshMenu()
    {
        if (_options == null)
        {
            return;
        }
        if (_menu.ItemCount != _options.Count)
        {
            _menu.Clear();
            for (int i = 0; i < _options.Count; i++)
            {
                _menu.AddRadioCheckItem(Describe(_options[i]), i);
            }
        }
        for (int i = 0; i < _options.Count; i++)
        {
            string text = Describe(_options[i]);
            if (_menu.GetItemText(i) != text)
            {
                _menu.SetItemText(i, text);
            }
            _menu.SetItemChecked(i, i == _selected);
        }
    }

    private static string Describe(WinRateOption option) => option.Detail + "  " + option.Formatted;
}
