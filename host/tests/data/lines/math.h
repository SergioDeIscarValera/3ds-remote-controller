inline int halved(int value)
{
    return value / 2;
}

inline int clamped(int value, int most)
{
    if (value > most)
        return most;
    return value;
}
