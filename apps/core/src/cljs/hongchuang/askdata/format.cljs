(ns hongchuang.askdata.format
  "数字与时间格式化 (与 AI Plane askdata/narrate.py 的 fmt_value 保持一致)。")

(defn- fixed [n d] (.toFixed (js/Number n) d))

(defn- grouped [n d]
  (.toLocaleString (js/Number n) "zh-CN" #js {:minimumFractionDigits d :maximumFractionDigits d}))

(defn value
  "按指标格式渲染数值: 元自动换算万/亿, % 乘 100。"
  [v fmt]
  (cond
    (nil? v) "—"
    (not (number? v)) (str v)
    :else
    (let [unit (:unit fmt)
          dec  (:decimals fmt)]
      (case unit
        "%" (str (fixed (* v 100) (or dec 1)) "%")
        "元" (let [a (js/Math.abs v)]
              (cond (>= a 1e8) (str (fixed (/ v 1e8) 2) " 亿元")
                    (>= a 1e4) (str (fixed (/ v 1e4) 1) " 万元")
                    :else (str (grouped v 2) " 元")))
        (let [d (or dec (if (== v (js/Math.round v)) 0 2))
              s (grouped v d)]
          (if unit (str s " " unit) s))))))

(defn pct-change [v]
  (cond (nil? v) "—"
        (pos? v) (str "↑" (fixed (* 100 v) 1) "%")
        (neg? v) (str "↓" (fixed (* -100 v) 1) "%")
        :else "持平"))

(defn window-label
  "[start end) → 可读区间 (end 为开区间)。"
  [[s e]]
  (when (and s e)
    (let [end (js/Date. (str e "T00:00:00"))
          _ (.setDate end (dec (.getDate end)))
          pad #(if (< % 10) (str "0" %) (str %))
          last-day (str (.getFullYear end) "-" (pad (inc (.getMonth end))) "-" (pad (.getDate end)))]
      (if (= s last-day) s (str s " ~ " last-day)))))

(defn datetime
  "ISO 时间戳 (UTC) → 本地 \"yyyy-MM-dd HH:mm\"。"
  [iso]
  (when iso
    (let [d (js/Date. iso)
          pad #(if (< % 10) (str "0" %) (str %))]
      (if (js/isNaN (.getTime d))
        (str iso)
        (str (.getFullYear d) "-" (pad (inc (.getMonth d))) "-" (pad (.getDate d))
             " " (pad (.getHours d)) ":" (pad (.getMinutes d)))))))
