import java.util.*;
import org.hipparchus.CalculusFieldElement;
import org.hipparchus.geometry.euclidean.threed.*;
import org.hipparchus.ode.nonstiff.DormandPrince853Integrator;
import org.orekit.forces.ForceModel;
import org.orekit.forces.gravity.J2OnlyPerturbation;
import org.orekit.frames.FramesFactory;
import org.orekit.orbits.*;
import org.orekit.propagation.*;
import org.orekit.propagation.numerical.NumericalPropagator;
import org.orekit.time.AbsoluteDate;
import org.orekit.utils.*;

// Offline scalar propagation only. Elapsed SI seconds, inertial axes fixed to plan.
// Decision support only. Not flight certification.
class MatchedOrbit implements ForceModel {
    static final AbsoluteDate START = AbsoluteDate.J2000_EPOCH;
    final double[] times;
    final Vector3D[] suns, moons;
    final double radius, pressureArea;
    final double solarMu, lunarMu;

    static Vector3D vector(Scanner in) {
        return new Vector3D(in.nextDouble(), in.nextDouble(), in.nextDouble());
    }

    MatchedOrbit(Scanner in) {
        radius = in.nextDouble();
        pressureArea = in.nextDouble();
        solarMu = in.nextDouble();
        lunarMu = in.nextDouble();
        int n = in.nextInt();
        times = new double[n];
        suns = new Vector3D[n];
        moons = new Vector3D[n];
        for (int i = 0; i < n; i++) {
            times[i] = in.nextDouble();
            suns[i] = vector(in);
            moons[i] = vector(in);
        }
    }

    static Vector3D attraction(Vector3D p) {
        return p.normalize().scalarMultiply(1 / p.getNormSq());
    }

    static Vector3D relative(Vector3D body, Vector3D r, double mu) {
        return attraction(body.subtract(r)).subtract(attraction(body)).scalarMultiply(mu);
    }

    public Vector3D acceleration(SpacecraftState state, double[] parameters) {
        double t = state.getDate().durationFrom(START);
        int i = Arrays.binarySearch(times, t);
        if (i < 0) i = -i - 2;
        i = Math.max(0, Math.min(i, times.length - 2));
        double w = (t - times[i]) / (times[i+1] - times[i]);
        Vector3D sun = new Vector3D(1-w, suns[i], w, suns[i+1]);
        Vector3D moon = new Vector3D(1-w, moons[i], w, moons[i+1]);
        Vector3D r = state.getPosition();
        Vector3D a = relative(sun, r, solarMu).add(relative(moon, r, lunarMu));
        if (r.dotProduct(sun) < 0 && r.crossProduct(sun.normalize()).getNorm() < radius)
            return a;
        return a.add(pressureArea / state.getMass(), attraction(r.subtract(sun)));
    }

    public boolean dependsOnPositionOnly() { return true; }
    public List<ParameterDriver> getParametersDrivers() { return List.of(); }
    public <T extends CalculusFieldElement<T>> FieldVector3D<T> acceleration(
            FieldSpacecraftState<T> state, T[] parameters) {
        throw new UnsupportedOperationException("Scalar propagation only");
    }

    public static void main(String[] args) {
        Scanner in = new Scanner(System.in).useLocale(Locale.ROOT);
        double mu = in.nextDouble(), re = in.nextDouble(), j2 = in.nextDouble();
        double duration = in.nextDouble(), mass = in.nextDouble();
        var pv = new PVCoordinates(vector(in), vector(in));
        var frame = FramesFactory.getGCRF();
        var orbit = new CartesianOrbit(pv, frame, START, mu);
        var prop = new NumericalPropagator(new DormandPrince853Integrator(1e-6, 30, 1e-9, 1e-13));
        prop.setOrbitType(OrbitType.CARTESIAN);
        prop.setInitialState(new SpacecraftState(orbit).withMass(mass));
        prop.addForceModel(new J2OnlyPerturbation(mu, re, j2, frame));
        prop.addForceModel(new MatchedOrbit(in));
        for (int k = 1; k <= 12; k++) {
            double t = duration * k / 12;
            var state = prop.propagate(START.shiftedBy(t));
            System.out.print(t);
            for (var vec : List.of(state.getPosition(), state.getVelocity()))
                for (double x : vec.toArray()) System.out.print(" " + x);
            System.out.println();
        }
    }
}
