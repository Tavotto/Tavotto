library(ggplot2)
months <- as.Date(c("2023-12-31", "2024-02-29", "2024-04-30"))
arms <- c("In_10%", "Out_25%")
logbook <- data.frame(
  month = months[c(2, 3, 2, 1, 1, 3)],
  arm = factor(arms[c(2, 1, 1, 2, 1, 2)], levels = arms),
  count = c(5, 8, 7, 8, 1, 4))
totals <- data.frame(month = months, total = c(9, 12, 12))
p <- ggplot(logbook, aes(month, count, fill = arm)) +
  geom_col(width = 26, colour = "#243148", linewidth = .55) +
  geom_text(data = totals, aes(month, total, label = total),
            inherit.aes = FALSE, colour = "#60361A", vjust = -.1, size = 3.75) +
  scale_fill_manual(values = c("#E1A628", "#387899")) +
  scale_x_date(breaks = months, date_labels = "%d %b") +
  scale_y_continuous(limits = c(0, 12.35), expand = expansion(mult = c(.02, 0))) +
  labs(title = "End of month", x = "Close", y = "Cases")
print(p)
