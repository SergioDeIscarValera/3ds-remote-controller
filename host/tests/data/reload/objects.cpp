// A C++ game that starts over in the tests: its globals are constructed before main.
// CHANGED gives it one more, another first value and a longer table. EDITED changes a method
// that its class defines.
#ifdef CHANGED
#define STRENGTH 9
#define PLACES 6
#else
#define STRENGTH 5
#define PLACES 4
#endif

#ifdef EDITED
#define SHARE 3
#else
#define SHARE 2
#endif

int registered;

extern "C" int __aeabi_atexit(void *, void (*)(void *), void *) {
    registered++;
    return 0;
}

extern "C" int __cxa_guard_acquire(int *guard) {
    return *guard == 0;
}

extern "C" void __cxa_guard_release(int *guard) {
    *guard = 1;
}

void *__dso_handle;

int constructions;

class Hero {
public:
    explicit Hero(int strength) : strength(strength) {
        constructions++;
    }

    ~Hero() {
        constructions--;
    }

    int blow() const {
        return strength * SHARE;
    }

    int strength;
};

Hero hero(STRENGTH);
#ifdef CHANGED
Hero rival(3);
#endif
int places[PLACES] = {1};
int score = 100;

extern "C" int strength(void) {
#ifdef CHANGED
    return hero.strength + rival.strength;
#else
    return hero.strength;
#endif
}

extern "C" int blow(void) {
    return hero.blow();
}

extern "C" int place(int index) {
    return places[index];
}

extern "C" int take_place(int index) {
    return ++places[index];
}

extern "C" int last_place(void) {
    return PLACES - 1;
}

extern "C" int spawn(int strength) {
    static Hero spawned(strength);
    return spawned.strength;
}

extern "C" int main(void) {
    return strength() + blow() + place(0) + take_place(1) + last_place() + spawn(2) + score;
}
